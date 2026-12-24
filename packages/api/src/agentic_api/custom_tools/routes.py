"""The workspace's own tools (15.4): connections (`/tool-connections`) and tools (`/tools`).

`POST /tool-connections`, `PUT /tool-connections/{id}/secret`, `GET /tool-connections`;
`POST /tools`, `POST /tools/{id}/versions`, `POST /tools/{id}/publish`, `GET /tools`,
`GET /tools/{id}`, `GET /tools/{id}/versions` and `POST /tools/{id}/versions/{v}/test`. Another
workspace's tool or connection is a `404`. A secret is never in a response, a log line or an audit
entry. An MCP version is read from the server when it is created."""

import logging
from typing import Annotated, Any, NoReturn
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.custom_tools.models import (
    CreateConnectionRequest,
    CreateToolRequest,
    PublishToolRequest,
    RemoteToolOut,
    RemoteToolsResponse,
    SetSecretRequest,
    TestToolRequest,
    TestToolResponse,
    ToolConnectionResponse,
    ToolConnectionsResponse,
    ToolErrorDetail,
    ToolsResponse,
    ToolSummaryOut,
    ToolVersionRequest,
    ToolVersionResponse,
    ToolVersionsResponse,
)
from agentic_api.runs.routes import existing_workspace
from agentic_runtime.custom_tools import MAX_VERSION, ToolEndpoint
from agentic_secrets import KeyProvider, SecretDecryptError
from agentic_store import (
    ConnectionExistsError,
    ConnectionInvalidError,
    ConnectionNotFoundError,
    CustomToolVersionOut,
    DefinitionDraftNotFoundError,
    NewToolVersion,
    ToolConnectionOut,
    ToolExistsError,
    ToolNotFoundError,
    ToolVersionInvalidError,
    ToolVersionNotFoundError,
    create_connection,
    create_tool,
    get_tool,
    get_tool_connection,
    list_tool_connections,
    list_tools,
)
from agentic_store.custom_tools import (
    add_version,
    audit_connection_listed,
    audit_tool_tested,
    connection_secret,
    list_versions,
    load_custom_versions,
    publish_version,
    set_connection_secret,
)
from agentic_store.workflows import AlreadyPublishedError
from agentic_tools.custom import (
    CallError,
    GuardPolicy,
    list_remote_tool,
    list_remote_tools,
    probe_version,
)

log = logging.getLogger(__name__)

connections_router = APIRouter(prefix="/tool-connections", tags=["tools"])
router = APIRouter(prefix="/tools", tags=["tools"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "No such workspace, tool, version or connection"}
}
_REFUSED: dict[int | str, dict[str, Any]] = {
    422: {"model": ToolErrorDetail, "description": "A fixed refusal code"}
}


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _keys(request: Request) -> KeyProvider:
    keys: KeyProvider | None = request.app.state.keys
    if keys is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "secrets are not configured: set MASTER_KEY_FILE on the API to store keys",
        )
    return keys


def _refuse(code: str, message: str, http: int) -> NoReturn:
    raise HTTPException(http, {"code": code, "message": message})


def _version(
    stored: CustomToolVersionOut, warnings: list[str] | None = None
) -> ToolVersionResponse:
    return ToolVersionResponse.model_validate({**stored.model_dump(), "warnings": warnings or []})


# Connections ------------------------------------------------------------------------------------


@connections_router.post(
    "",
    operation_id="createToolConnection",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ToolErrorDetail, "description": "`connection_exists`"}, **_REFUSED},
)
async def create_connection_route(
    body: CreateConnectionRequest, request: Request, workspace_id: Workspace
) -> ToolConnectionResponse:
    """Register an endpoint a team hosts, with its credential, encrypted under the workspace's
    data key. `base_url` never changes after this: moving to another host is a new connection.
    Audited as `tool_connection.created` (id, kind, host), never the secret."""
    keys = _keys(request)
    try:
        stored = await create_connection(
            _sessions(request),
            keys,
            workspace_id,
            connection_id=body.connection_id,
            name=body.name,
            kind=body.kind,
            base_url=body.base_url,
            auth=body.auth,
            header_name=body.header_name,
            secret=body.secret,
        )
    except ConnectionExistsError:
        _refuse(
            "connection_exists",
            f"connection {body.connection_id} exists; a connection's host never changes",
            status.HTTP_409_CONFLICT,
        )
    except ConnectionInvalidError as e:
        _refuse(e.code, str(e), status.HTTP_422_UNPROCESSABLE_CONTENT)
    return ToolConnectionResponse.model_validate(stored.model_dump())


@connections_router.put(
    "/{connection_id}/secret",
    operation_id="setToolConnectionSecret",
    responses={**_NOT_FOUND, **_REFUSED},
)
async def set_secret(
    connection_id: str, body: SetSecretRequest, request: Request, workspace_id: Workspace
) -> ToolConnectionResponse:
    """Replace the connection's secret. It creates no new tool version. Audited as
    `tool_connection.secret_set` (id and `key_hint`)."""
    try:
        stored = await set_connection_secret(
            _sessions(request), _keys(request), workspace_id, connection_id, body.secret
        )
    except ConnectionNotFoundError as e:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"connection {connection_id} not found"
        ) from e
    except ConnectionInvalidError as e:
        _refuse(e.code, str(e), status.HTTP_422_UNPROCESSABLE_CONTENT)
    # Explorer sessions of this process hold the old secret.
    request.app.state.explorer.close_connection(workspace_id, connection_id)
    return ToolConnectionResponse.model_validate(stored.model_dump())


@connections_router.get(
    "", operation_id="listToolConnections", responses={404: {"description": "No such workspace"}}
)
async def list_connections_route(
    request: Request, workspace_id: Workspace
) -> ToolConnectionsResponse:
    """The workspace's connections by id: never a secret, only its last characters."""
    rows = await list_tool_connections(_sessions(request), workspace_id)
    return ToolConnectionsResponse(
        items=[ToolConnectionResponse.model_validate(r.model_dump()) for r in rows]
    )


async def _connection_secret(
    request: Request, workspace_id: UUID, connection: ToolConnectionOut
) -> SecretStr | None:
    if not connection.has_secret:
        return None
    try:
        return await connection_secret(
            _sessions(request), _keys(request), workspace_id, connection.connection_id
        )
    except SecretDecryptError:
        return None


@connections_router.get(
    "/{connection_id}/remote-tools",
    operation_id="listRemoteTools",
    responses={**_NOT_FOUND, **_REFUSED},
)
async def remote_tools(
    connection_id: str, request: Request, workspace_id: Workspace
) -> RemoteToolsResponse:
    """The tools an MCP connection's server lists, for the definition form's select. It goes
    through the guarded client like version creation. `422 not_mcp` for an HTTP connection, and
    the call's own fixed code when the server cannot be reached. Audited as
    `tool_connection.listed`: id, host and count, never names or schemas."""
    sessions = _sessions(request)
    try:
        connection = await get_tool_connection(sessions, workspace_id, connection_id)
    except ConnectionNotFoundError as e:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"connection {connection_id} not found"
        ) from e
    if connection.kind != "mcp":
        _refuse(
            "not_mcp",
            f"connection {connection_id} is an HTTP connection: only an MCP server lists tools",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    secret = await _connection_secret(request, workspace_id, connection)
    endpoint = ToolEndpoint.model_validate(
        {k: getattr(connection, k) for k in ToolEndpoint.model_fields}
    )
    try:
        listed = await list_remote_tools(endpoint, secret, GuardPolicy.from_env())
    except CallError as e:
        _refuse(e.code, e.text(), status.HTTP_422_UNPROCESSABLE_CONTENT)
    await audit_connection_listed(
        sessions,
        workspace_id,
        connection_id,
        host=urlsplit(connection.base_url).hostname or "",
        count=len(listed),
    )
    return RemoteToolsResponse(items=[RemoteToolOut.model_validate(t.model_dump()) for t in listed])


# Tools ------------------------------------------------------------------------------------------


async def _definition(
    request: Request, workspace_id: UUID, body: ToolVersionRequest
) -> tuple[NewToolVersion, list[str]]:
    """The version `body` defines. For an MCP connection the server is asked for its listing of
    `remote_tool` now: the schemas and annotations come from it, the description from the author
    when given."""
    sessions = _sessions(request)
    try:
        connection = await get_tool_connection(sessions, workspace_id, body.connection_id)
    except ConnectionNotFoundError as e:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"connection {body.connection_id} not found"
        ) from e
    warnings: list[str] = []
    fields = body.model_dump(exclude={"description", "input_schema", "tool_id", "from_draft"})
    if connection.kind == "http":
        if body.description is None or body.input_schema is None:
            _refuse(
                "definition_incomplete",
                "an HTTP tool needs a `description` and an `input_schema`",
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        return NewToolVersion(
            **fields, description=body.description, input_schema=body.input_schema
        ), warnings
    if body.remote_tool is None:
        _refuse(
            "remote_tool_invalid",
            "an MCP tool needs `remote_tool`, the tool's name on the server",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    secret = None
    if connection.has_secret:
        try:
            secret = await connection_secret(
                sessions, _keys(request), workspace_id, connection.connection_id
            )
        except SecretDecryptError:
            secret = None
    endpoint = ToolEndpoint.model_validate(
        {k: getattr(connection, k) for k in ToolEndpoint.model_fields}
    )
    try:
        listed = await list_remote_tool(
            endpoint, secret, body.remote_tool, GuardPolicy.from_env(), timeout_s=body.timeout_s
        )
    except CallError as e:
        _refuse(e.code, e.text(), status.HTTP_422_UNPROCESSABLE_CONTENT)
    description = (body.description or listed.description or body.remote_tool)[:1024]
    read_only = (listed.annotations or {}).get("readOnlyHint") is True
    if not body.writes and not read_only:
        warnings.append(
            "the server does not say this tool is read-only (`readOnlyHint`), but `writes` is "
            "false; check that it never changes anything"
        )
    fields = body.model_dump(
        exclude={"description", "input_schema", "output_schema", "tool_id", "from_draft"}
    )
    return NewToolVersion(
        **fields,
        description=description,
        input_schema=listed.input_schema,
        output_schema=listed.output_schema,
        annotations=listed.annotations,
    ), warnings


def _refused_version(e: ToolVersionInvalidError) -> NoReturn:
    _refuse(e.code, str(e), status.HTTP_422_UNPROCESSABLE_CONTENT)


@router.post(
    "",
    operation_id="createTool",
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No such workspace or connection"},
        409: {"model": ToolErrorDetail, "description": "`tool_exists`"},
        **_REFUSED,
    },
)
async def create(
    body: CreateToolRequest, request: Request, workspace_id: Workspace
) -> ToolVersionResponse:
    """Create `custom.<tool_id>` as a draft, version 1. Publish it before a workflow can pin it.
    Audited as `tool.created`: ids, versions, host and sizes, never schemas or text."""
    version, warnings = await _definition(request, workspace_id, body)
    try:
        stored = await create_tool(
            _sessions(request),
            workspace_id,
            tool_id=body.tool_id,
            version=version,
            source=body.from_draft.stored() if body.from_draft else None,
        )
    except ToolExistsError:
        _refuse(
            "tool_exists",
            f"tool {body.tool_id} exists; add a version with POST /tools/{body.tool_id}/versions",
            status.HTTP_409_CONFLICT,
        )
    except ConnectionNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection not found") from e
    except ToolVersionInvalidError as e:
        _refused_version(e)
    except DefinitionDraftNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return _version(stored, warnings)


@router.get("", operation_id="listTools", responses={404: {"description": "No such workspace"}})
async def list_all(request: Request, workspace_id: Workspace) -> ToolsResponse:
    """The workspace's tools by id, each with its latest version's description and legs and its
    highest published version."""
    rows = await list_tools(_sessions(request), workspace_id)
    return ToolsResponse(items=[ToolSummaryOut.model_validate(r.model_dump()) for r in rows])


@router.get("/{tool_id}", operation_id="getTool", responses=_NOT_FOUND)
async def get(
    tool_id: str,
    request: Request,
    workspace_id: Workspace,
    version: Annotated[
        int | None, Query(ge=1, le=MAX_VERSION, description="Default: the latest.")
    ] = None,
) -> ToolVersionResponse:
    """One version of a tool, the latest by default, with the endpoint it was published against."""
    try:
        stored = await get_tool(_sessions(request), workspace_id, tool_id, version)
    except (ToolNotFoundError, ToolVersionNotFoundError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _missing(tool_id, version)) from e
    return _version(stored)


def _missing(tool_id: str, version: int | None = None) -> str:
    return f"tool {tool_id} not found" + ("" if version is None else f" at version {version}")


@router.get("/{tool_id}/versions", operation_id="listToolVersions", responses=_NOT_FOUND)
async def versions(tool_id: str, request: Request, workspace_id: Workspace) -> ToolVersionsResponse:
    """Every version of a tool, newest first."""
    try:
        stored = await list_versions(_sessions(request), workspace_id, tool_id)
    except ToolNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _missing(tool_id)) from e
    return ToolVersionsResponse(items=[_version(s) for s in stored])


@router.post(
    "/{tool_id}/versions",
    operation_id="addToolVersion",
    status_code=status.HTTP_201_CREATED,
    responses={**_NOT_FOUND, **_REFUSED},
)
async def add(
    tool_id: str, body: ToolVersionRequest, request: Request, workspace_id: Workspace
) -> ToolVersionResponse:
    """The next version of a tool, which keeps its connection. Audited as `tool.versioned`."""
    version, warnings = await _definition(request, workspace_id, body)
    try:
        stored = await add_version(_sessions(request), workspace_id, tool_id, version)
    except ToolNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _missing(tool_id)) from e
    except ConnectionNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection not found") from e
    except ToolVersionInvalidError as e:
        _refused_version(e)
    return _version(stored, warnings)


@router.post(
    "/{tool_id}/publish",
    operation_id="publishTool",
    responses={
        **_NOT_FOUND,
        409: {"model": ToolErrorDetail, "description": "`already_published`"},
    },
)
async def publish(
    tool_id: str, body: PublishToolRequest, request: Request, workspace_id: Workspace
) -> ToolVersionResponse:
    """Publish a version. Once a tool has a published version, its other versions are drafts no
    workflow can pin; a tool never published can be pinned at any version. There is no unpublish
    and no delete. Audited as `tool.published`."""
    try:
        stored = await publish_version(_sessions(request), workspace_id, tool_id, body.version)
    except (ToolNotFoundError, ToolVersionNotFoundError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _missing(tool_id, body.version)) from e
    except AlreadyPublishedError:
        _refuse(
            "already_published",
            f"version {body.version} is published already",
            status.HTTP_409_CONFLICT,
        )
    return _version(stored)


@router.post(
    "/{tool_id}/versions/{version}/test",
    operation_id="testToolVersion",
    responses={**_NOT_FOUND, **_REFUSED},
)
async def test_version(
    tool_id: str,
    version: int,
    body: TestToolRequest,
    request: Request,
    workspace_id: Workspace,
) -> TestToolResponse:
    """Call the endpoint for real, through the guarded client, with `arguments`: its status, how
    long it took, the output after redaction and the schema checks. A tool that writes needs
    `write: true`. Audited as `tool.tested` (ids and outcome), never the arguments or the output."""
    sessions = _sessions(request)
    loaded = await load_custom_versions(sessions, workspace_id, [(tool_id, version)])
    data = loaded.get((tool_id, version))
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _missing(tool_id, version))
    if data.writes and not body.write:
        _refuse(
            "write_not_confirmed",
            f"{tool_id} writes: set `write: true` to call it for real",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    secret = None
    keys: KeyProvider | None = request.app.state.keys
    if keys is not None:
        try:
            secret = await connection_secret(
                sessions, keys, workspace_id, data.endpoint.connection_id
            )
        except (ConnectionNotFoundError, SecretDecryptError):
            secret = None
    result = await probe_version(
        data, secret, body.arguments, GuardPolicy.from_env(), f"test-{tool_id}"
    )
    await audit_tool_tested(
        sessions, workspace_id, tool_id, version, ok=result.ok, code=result.code, wrote=data.writes
    )
    return TestToolResponse.model_validate(result.model_dump())

"""The MCP explorer (15.8): `/tool-connections/{id}/explorer-sessions`.

`POST` connects; the session then answers `GET /{sid}/events` (SSE: every exchange and
notification), `GET /{sid}/exchanges/{seq}`, `POST /{sid}/ping`, the four lists,
`read-resource`, `get-prompt` and `call-tool`; `DELETE /{sid}` closes it. All take
`?workspace_id=`. A session belongs to one workspace and one connection: an unknown, closed or
other process's one is `404 session_gone`. What a server says is data, redacted of the
connection's secret. Audit entries hold counts and sizes, never a URI, arguments or an answer."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterable, Awaitable, Callable
from typing import Annotated, Any, NoReturn
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api.custom_tools.explorer import (
    Entry,
    ExplorerRegistry,
    SessionGoneError,
    TooManySessionsError,
)
from agentic_api.custom_tools.models import (
    CallExplorerToolRequest,
    ExplorerClosedFrame,
    ExplorerExchangeFrame,
    ExplorerNotificationFrame,
    ExplorerPromptsResponse,
    ExplorerResourcesResponse,
    ExplorerSessionResponse,
    ExplorerStreamFrame,
    ExplorerTemplatesResponse,
    ExplorerToolsResponse,
    GetPromptRequest,
    ReadResourceRequest,
    TestToolResponse,
    ToolErrorDetail,
)
from agentic_api.runs.routes import existing_workspace
from agentic_runtime.custom_tools import CONNECTION_NOT_USABLE, ToolEndpoint
from agentic_secrets import KeyProvider, SecretDecryptError
from agentic_secrets.redact import redact
from agentic_store import ConnectionNotFoundError, ToolConnectionOut, get_tool_connection
from agentic_store.custom_tools import ExplorerAction, audit_explorer, connection_secret
from agentic_tools.custom import (
    WRITE_NOT_CONFIRMED,
    CallError,
    ExchangeDetail,
    ExplorerSession,
    GuardPolicy,
    PingResult,
    PromptRendered,
    ResourceRead,
    expand_template,
)

router = APIRouter(prefix="/tool-connections/{connection_id}/explorer-sessions", tags=["tools"])

Workspace = Annotated[UUID, Depends(existing_workspace)]

# The stream re-reads this often even when nothing changed, so a closed session is noticed.
RECHECK_S = 5.0

_GONE: dict[int | str, dict[str, Any]] = {
    404: {"model": ToolErrorDetail, "description": "`session_gone`, or no such workspace"}
}
_REFUSED: dict[int | str, dict[str, Any]] = {
    **_GONE,
    422: {"model": ToolErrorDetail, "description": "A fixed refusal code"},
}


def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    return request.app.state.sessions


def _registry(request: Request) -> ExplorerRegistry:
    return request.app.state.explorer


def _refuse(code: str, message: str, http: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> NoReturn:
    raise HTTPException(http, {"code": code, "message": message})


def _gone() -> NoReturn:
    _refuse(
        "session_gone",
        "the explorer session has ended; reconnect",
        status.HTTP_404_NOT_FOUND,
    )


def _entry(request: Request, connection_id: str, session_id: str, workspace_id: Workspace) -> Entry:
    try:
        return _registry(request).get(workspace_id, connection_id, session_id)
    except SessionGoneError:
        _gone()


Session = Annotated[Entry, Depends(_entry)]


async def _connection(
    request: Request, workspace_id: UUID, connection_id: str
) -> ToolConnectionOut:
    try:
        connection = await get_tool_connection(_sessions(request), workspace_id, connection_id)
    except ConnectionNotFoundError as e:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"connection {connection_id} not found"
        ) from e
    if connection.kind != "mcp":
        _refuse(
            "not_mcp",
            f"connection {connection_id} is an HTTP connection: only an MCP server is explored",
        )
    return connection


async def _secret(
    request: Request, workspace_id: UUID, connection: ToolConnectionOut
) -> SecretStr | None:
    if connection.auth == "none":
        return None
    keys: KeyProvider | None = request.app.state.keys
    if keys is not None and connection.has_secret:
        with contextlib.suppress(SecretDecryptError):
            found = await connection_secret(
                _sessions(request), keys, workspace_id, connection.connection_id
            )
            if found is not None:
                return found
    _refuse(CONNECTION_NOT_USABLE, "the tool's connection needs a secret and has none")


async def _audit(
    request: Request,
    workspace_id: UUID,
    connection_id: str,
    host: str,
    action: ExplorerAction,
    *,
    code: str | None = None,
    **details: str | int | bool,
) -> None:
    await audit_explorer(
        _sessions(request),
        workspace_id,
        connection_id,
        action,
        host=host,
        code=code,
        details=dict(details),
    )


async def _act[T](
    request: Request,
    entry: Entry,
    work: Callable[[ExplorerSession], Awaitable[T]],
) -> T:
    """Run `work` on the session, which is not idle meanwhile."""
    with _registry(request).using(entry):
        return await work(entry.session)


@router.post(
    "",
    operation_id="openExplorerSession",
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No such workspace or connection"},
        422: {"model": ToolErrorDetail, "description": "`not_mcp` or the connection's code"},
        429: {"model": ToolErrorDetail, "description": "`too_many_sessions`"},
    },
)
async def open_session(
    connection_id: str, request: Request, workspace_id: Workspace
) -> ExplorerSessionResponse:
    """Connect to an MCP connection's server and keep the session until it is closed, idle for
    60 s or 30 minutes old. Audited as `tool_connection.session_opened`."""
    connection = await _connection(request, workspace_id, connection_id)
    registry = _registry(request)
    generation = registry.generation(workspace_id, connection_id)
    secret = await _secret(request, workspace_id, connection)
    host = urlsplit(connection.base_url).hostname or ""
    session = ExplorerSession(
        ToolEndpoint.model_validate({k: getattr(connection, k) for k in ToolEndpoint.model_fields}),
        secret,
        GuardPolicy.from_env(),
    )
    try:
        entry = await registry.open(
            workspace_id, connection_id, host, session, generation=generation
        )
    except TooManySessionsError:
        _refuse(
            "too_many_sessions",
            "too many explorer sessions are open; close one and try again",
            status.HTTP_429_TOO_MANY_REQUESTS,
        )
    except SessionGoneError:
        _gone()
    except CallError as e:
        await _audit(
            request,
            workspace_id,
            connection_id,
            host,
            "tool_connection.session_opened",
            code=e.code,
        )
        _refuse(e.code, redact(e.text()))
    await _audit(request, workspace_id, connection_id, host, "tool_connection.session_opened")
    assert session.server is not None
    return ExplorerSessionResponse(
        **session.server.model_dump(),
        session_id=entry.session_id,
        notification_stream=session.notification_stream,
        expires_at=entry.expires_at,
    )


@router.delete(
    "/{session_id}",
    operation_id="closeExplorerSession",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_GONE,
)
async def close_session(request: Request, entry: Session) -> None:
    """Close the session, on the server too."""
    _registry(request).close(entry, "closed")


def _frame(data: str, event: str, rev: int | None = None) -> ServerSentEvent:
    return ServerSentEvent(raw_data=data, event=event, id=None if rev is None else str(rev))


# The frame models are added to the OpenAPI components in app.py.
_SSE_EXPLORER: dict[str, Any] = {
    "responses": {
        "200": {
            "content": {
                "text/event-stream": {
                    "itemSchema": {
                        "required": ["data"],
                        "properties": {
                            "data": {
                                "type": "string",
                                "contentMediaType": "application/json",
                                "contentSchema": {
                                    "anyOf": [
                                        {"$ref": f"#/components/schemas/{m.__name__}"}
                                        for m in (
                                            ExplorerExchangeFrame,
                                            ExplorerNotificationFrame,
                                            ExplorerStreamFrame,
                                            ExplorerClosedFrame,
                                        )
                                    ]
                                },
                            }
                        },
                    }
                }
            }
        }
    }
}


@router.get(
    "/{session_id}/events",
    response_class=EventSourceResponse,
    operation_id="streamExplorerEvents",
    responses=_GONE,
    openapi_extra=_SSE_EXPLORER,
)
async def stream_events(
    request: Request,
    entry: Session,
    last_event_id: Annotated[int | None, Header(ge=0)] = None,
) -> AsyncIterable[ServerSentEvent]:
    """The session's History as it grows: `exchange` and `notification` frames (their `id` is
    what `Last-Event-ID` replays from), `stream` when the server's notification stream opens or
    goes, and `closed` with the reason, after which the stream ends. Bodies are not sent, except
    a notification's: `GET .../exchanges/{seq}` gives them."""
    log = entry.session.log
    last = last_event_id or 0
    stream_said: bool | None = None
    with _registry(request).streaming(entry):
        while True:
            changed = log.changed
            if stream_said != entry.session.notification_stream:
                stream_said = entry.session.notification_stream
                yield _frame(ExplorerStreamFrame(open=stream_said).model_dump_json(), "stream")
            # Everything is read before the first yield: entries change while a frame is being
            # sent, and `last` must not move past one that was not.
            closed = entry.closed
            frames: list[ServerSentEvent] = []
            for item in log.since(last):
                last = item.rev
                summary = item.summary().model_dump()
                if item.kind == "notification" and item.direction == "server":
                    frame = ExplorerNotificationFrame(
                        **summary,
                        dropped=log.dropped,
                        message=item.request,
                        message_cut=item.request_cut,
                    )
                    frames.append(_frame(frame.model_dump_json(), "notification", item.rev))
                else:
                    frame = ExplorerExchangeFrame(**summary, dropped=log.dropped)
                    frames.append(_frame(frame.model_dump_json(), "exchange", item.rev))
            for sent in frames:
                yield sent
            if closed is not None:
                yield _frame(ExplorerClosedFrame(reason=closed).model_dump_json(), "closed")
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), RECHECK_S)


@router.get("/{session_id}/exchanges/{seq}", operation_id="getExplorerExchange", responses=_GONE)
async def get_exchange(request: Request, seq: int, entry: Session) -> ExchangeDetail:
    """One request and its response, as sent and received, redacted. `404` when it was
    dropped."""
    found = entry.session.log.get(seq)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "this exchange is no longer kept")
    with _registry(request).using(entry):
        return found.detail()


@router.post("/{session_id}/ping", operation_id="pingExplorerSession", responses=_GONE)
async def ping(request: Request, entry: Session) -> PingResult:
    """`ping`, or on a 2026-07-28 server `server/discover`: whether it answered and how fast."""
    return await _act(request, entry, lambda s: s.ping())


async def _listed[T](
    request: Request,
    workspace_id: UUID,
    entry: Entry,
    which: str,
    work: Callable[[ExplorerSession], Awaitable[list[T]]],
) -> list[T]:
    try:
        items = await _act(request, entry, work)
    except CallError as e:
        await _audit(
            request,
            workspace_id,
            entry.connection_id,
            entry.host,
            "tool_connection.listed",
            code=e.code,
            list=which,
            count=0,
        )
        _refuse(e.code, redact(e.text()))
    await _audit(
        request,
        workspace_id,
        entry.connection_id,
        entry.host,
        "tool_connection.listed",
        list=which,
        count=len(items),
    )
    return items


@router.get("/{session_id}/tools", operation_id="listExplorerTools", responses=_REFUSED)
async def list_tools(
    request: Request, entry: Session, workspace_id: Workspace
) -> ExplorerToolsResponse:
    """The server's tools, always read from the server."""
    return ExplorerToolsResponse(
        items=await _listed(request, workspace_id, entry, "tools", lambda s: s.tools())
    )


@router.get("/{session_id}/resources", operation_id="listExplorerResources", responses=_REFUSED)
async def list_resources(
    request: Request, entry: Session, workspace_id: Workspace
) -> ExplorerResourcesResponse:
    return ExplorerResourcesResponse(
        items=await _listed(request, workspace_id, entry, "resources", lambda s: s.resources())
    )


@router.get(
    "/{session_id}/resource-templates",
    operation_id="listExplorerResourceTemplates",
    responses=_REFUSED,
)
async def list_resource_templates(
    request: Request, entry: Session, workspace_id: Workspace
) -> ExplorerTemplatesResponse:
    return ExplorerTemplatesResponse(
        items=await _listed(
            request, workspace_id, entry, "resource_templates", lambda s: s.resource_templates()
        )
    )


@router.get("/{session_id}/prompts", operation_id="listExplorerPrompts", responses=_REFUSED)
async def list_prompts(
    request: Request, entry: Session, workspace_id: Workspace
) -> ExplorerPromptsResponse:
    return ExplorerPromptsResponse(
        items=await _listed(request, workspace_id, entry, "prompts", lambda s: s.prompts())
    )


@router.post("/{session_id}/read-resource", operation_id="readExplorerResource", responses=_REFUSED)
async def read_resource(
    body: ReadResourceRequest, request: Request, entry: Session, workspace_id: Workspace
) -> ResourceRead:
    """Read one resource. A binary one comes back as its type and size only."""
    uri = body.uri
    if body.uri_template is not None:
        try:
            uri = expand_template(body.uri_template, body.values)
        except ValueError:
            _refuse("uri_template_invalid", "the URI template cannot be read")
    assert uri is not None
    try:
        read = await _act(request, entry, lambda s: s.read_resource(uri))
    except CallError as e:
        await _audit(
            request,
            workspace_id,
            entry.connection_id,
            entry.host,
            "tool_connection.resource_read",
            code=e.code,
        )
        _refuse(e.code, redact(e.text()))
    await _audit(
        request,
        workspace_id,
        entry.connection_id,
        entry.host,
        "tool_connection.resource_read",
        count=len(read.contents),
        bytes_in=sum(c.size for c in read.contents),
    )
    return read


@router.post("/{session_id}/get-prompt", operation_id="getExplorerPrompt", responses=_REFUSED)
async def get_prompt(
    body: GetPromptRequest, request: Request, entry: Session, workspace_id: Workspace
) -> PromptRendered:
    """Render one of the server's prompts with `arguments`."""
    try:
        rendered = await _act(request, entry, lambda s: s.get_prompt(body.name, body.arguments))
    except CallError as e:
        await _audit(
            request,
            workspace_id,
            entry.connection_id,
            entry.host,
            "tool_connection.prompt_rendered",
            code=e.code,
            prompt=redact(body.name),
        )
        _refuse(e.code, redact(e.text()))
    await _audit(
        request,
        workspace_id,
        entry.connection_id,
        entry.host,
        "tool_connection.prompt_rendered",
        prompt=redact(body.name),
        count=len(rendered.messages),
        bytes_in=sum(len((m.text or "").encode()) for m in rendered.messages),
    )
    return rendered


@router.post("/{session_id}/call-tool", operation_id="callExplorerTool", responses=_REFUSED)
async def call_tool(
    body: CallExplorerToolRequest, request: Request, entry: Session, workspace_id: Workspace
) -> TestToolResponse:
    """Call a tool, for real. Arguments that do not match its input schema are reported and
    nothing is sent; a tool the server does not say is read-only needs `confirm: true`
    (`422 write_not_confirmed`)."""
    try:
        result = await _act(
            request,
            entry,
            lambda s: s.try_tool(body.name, body.arguments, confirm=body.confirm),
        )
    except CallError as e:
        if e.code == WRITE_NOT_CONFIRMED:
            _refuse(e.code, "the server does not say this tool is read-only: set `confirm: true`")
        await _audit(
            request,
            workspace_id,
            entry.connection_id,
            entry.host,
            "tool_connection.tool_tried",
            code=e.code,
            tool=redact(body.name),
        )
        _refuse(e.code, redact(e.text()))
    await _audit(
        request,
        workspace_id,
        entry.connection_id,
        entry.host,
        "tool_connection.tool_tried",
        code=result.code,
        tool=redact(body.name),
        bytes_out=result.bytes_out,
        bytes_in=result.bytes_in,
    )
    return TestToolResponse.model_validate(json.loads(result.model_dump_json()))

"""`POST /tool-connections/{id}/prompt-captures` (15.9): render one of an MCP server's prompts
with a marker for each argument, and turn the markers found into slots.

It keeps no session, so any API process can answer. Nothing is stored but an audit entry of
counts and codes: the person reads the text and saves it with `POST /prompts`."""

import contextlib
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import SecretStr

from agentic_api.prompts.models import (
    CapturedArgumentOut,
    CapturePromptRequest,
    CaptureRefusalOut,
    PromptCaptureResponse,
    PromptErrorDetail,
)
from agentic_api.prompts.routes import Workspace, check_argument_names, check_text, refuse
from agentic_runtime.custom_tools import ERROR_BODY_CAP, ToolEndpoint
from agentic_runtime.prompts import (
    ARGUMENT_VALUE_MAX,
    DESCRIPTION_MAX,
    OmittedContent,
    make_markers,
    messages_text,
    place_slots,
    refused_arguments,
    unmark,
)
from agentic_secrets import KeyProvider, SecretDecryptError
from agentic_secrets.redact import redact, registered
from agentic_store import (
    ConnectionNotFoundError,
    ToolConnectionOut,
    audit_prompt_capture,
    get_tool_connection,
)
from agentic_store.custom_tools import connection_secret
from agentic_tools.custom import CallError, GuardPolicy, McpSession
from agentic_tools.custom.errors import MCP_ERROR

router = APIRouter(prefix="/tool-connections", tags=["prompts"])

_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"description": "No such workspace or connection"},
    409: {"model": PromptErrorDetail, "description": "`tool_connection_not_usable`"},
    422: {"model": PromptErrorDetail, "description": "A fixed refusal code"},
}


async def _secret(
    request: Request, workspace_id: Workspace, connection: ToolConnectionOut
) -> SecretStr | None:
    if connection.auth == "none":
        return None
    keys: KeyProvider | None = request.app.state.keys
    if keys is not None and connection.has_secret:
        with contextlib.suppress(SecretDecryptError):
            found = await connection_secret(
                request.app.state.sessions, keys, workspace_id, connection.connection_id
            )
            if found is not None:
                return found
    refuse(
        "tool_connection_not_usable",
        "the tool's connection needs a secret and has none",
        status.HTTP_409_CONFLICT,
    )


@router.post("/{connection_id}/prompt-captures", operation_id="capturePrompt", responses=_RESPONSES)
async def capture(
    connection_id: str, body: CapturePromptRequest, request: Request, workspace_id: Workspace
) -> PromptCaptureResponse:
    """Render a prompt of the connection's server once and give its text with a `{{argument}}`
    slot where each argument's marker came back. A server that refuses the rendering is a `200`
    with `refusal` and no text. Audited as `prompt.captured`: counts and codes only."""
    sessions = request.app.state.sessions
    try:
        connection = await get_tool_connection(sessions, workspace_id, connection_id)
    except ConnectionNotFoundError as e:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"connection {connection_id} not found"
        ) from e
    if connection.kind != "mcp":
        refuse("connection_not_mcp", f"connection {connection_id} is not an MCP server")
    if any(len(v) > ARGUMENT_VALUE_MAX for v in body.samples.values()):
        refuse("prompt_too_large", f"a sample is longer than {ARGUMENT_VALUE_MAX} characters")
    secret = await _secret(request, workspace_id, connection)
    try:
        # Registered for the whole capture, so that whatever the server says is redacted of it.
        with nullcontext() if secret is None else registered(secret):
            result = await _render(connection, secret, body)
    except CallError as e:
        await audit_prompt_capture(sessions, workspace_id, connection_id, code=e.code)
        refuse(e.code, redact(e.text()))
    except HTTPException as e:
        detail: Any = e.detail
        await audit_prompt_capture(sessions, workspace_id, connection_id, code=detail["code"])
        raise
    statuses = [a.status for a in result.arguments]
    await audit_prompt_capture(
        sessions,
        workspace_id,
        connection_id,
        code=None if result.refusal is None else result.refusal.code,
        details={
            "argument_count": len(statuses),
            "placed_count": statuses.count("placed"),
            "text_chars": len(result.text),
            "omitted_count": len(result.omitted),
        },
    )
    return result


async def _render(
    connection: ToolConnectionOut, secret: SecretStr | None, body: CapturePromptRequest
) -> PromptCaptureResponse:
    session = McpSession(
        ToolEndpoint.model_validate({k: getattr(connection, k) for k in ToolEndpoint.model_fields}),
        secret,
        GuardPolicy.from_env(),
    )
    captured_at = datetime.now(UTC)
    try:
        description, listed = await session.prompt_arguments(body.prompt)
        declared = {a.name: a for a in listed}
        check_argument_names([redact(name) for name in declared])
        samples = {k: v for k, v in body.samples.items() if k in declared and v}
        markers = make_markers(name for name in declared if name not in samples)
        statuses: dict[str, str] = dict.fromkeys(samples, "sample")
        text = ""
        omitted: list[OmittedContent] = []
        refusal: CaptureRefusalOut | None = None
        try:
            rendered = await session.get_prompt(body.prompt, {**markers, **samples})
        except CallError as e:
            if e.code != MCP_ERROR:
                raise
            said = e.detail or ""
            refused = refused_arguments(said, markers)
            statuses |= {n: "refused" if n in refused else "not_found" for n in markers}
            refusal = CaptureRefusalOut(code=e.code, message=unmark(said, markers)[:ERROR_BODY_CAP])
        else:
            text, omitted = messages_text(rendered.messages)
            text, placed = place_slots(text, markers)
            statuses |= {n: "placed" if n in placed else "not_found" for n in markers}
            omitted = [
                o if o.uri is None else o.model_copy(update={"uri": place_slots(o.uri, markers)[0]})
                for o in omitted
            ]
            description = description or rendered.description
            check_text(text)
    finally:
        await session.aclose()

    def described(value: str | None) -> str | None:
        if value is None:
            return None
        return place_slots(redact(value), markers)[0][:DESCRIPTION_MAX]

    return PromptCaptureResponse(
        prompt=body.prompt,
        description=described(description),
        arguments=[
            CapturedArgumentOut.model_validate(
                {
                    "name": name,
                    "description": described(argument.description),
                    "required": bool(argument.required),
                    "status": statuses[name],
                }
            )
            for name, argument in declared.items()
        ],
        text=text,
        omitted=omitted,
        refusal=refusal,
        captured_at=captured_at,
    )

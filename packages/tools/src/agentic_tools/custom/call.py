"""One guarded call of a pinned version, for the worker's executor and the API's test."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import JsonValue, SecretStr

from agentic_runtime.custom_tools import (
    CONNECTION_NOT_USABLE,
    TOOL_CHANGED,
    CustomToolVersionData,
    schema_digest,
)
from agentic_secrets.redact import redact, redact_json, registered

from .errors import CallError
from .http import RawAnswer, call_http
from .mcp import McpSession, mcp_error_text
from .net import GuardPolicy

MCP_ERROR: str = "mcp_error"
"""The code of an MCP result that says `isError`: its text is the server's, redacted and cut."""


@dataclass(frozen=True)
class Outcome:
    """The result of one call, redacted, with what the request event reports."""

    answer: RawAnswer | None
    error: CallError | None
    ms: int
    bytes_out: int
    bytes_in: int
    status: int | None


def needs_secret(version: CustomToolVersionData) -> bool:
    return version.endpoint.auth != "none"


def redacted_json(value: JsonValue) -> JsonValue:
    return redact_json(value)


async def perform(
    version: CustomToolVersionData,
    secret: SecretStr | None,
    arguments: dict[str, JsonValue],
    policy: GuardPolicy,
    *,
    run_id: str,
    node_id: str | None,
    session: Callable[[], McpSession] | None = None,
) -> Outcome:
    """Call the endpoint, never raising: a failure is `Outcome.error` with a fixed code. The text
    and data of an answer are redacted with the connection's own secret registered for the whole
    call. `session` gives the MCP session of the connection (an MCP version needs it)."""
    started = time.monotonic()
    answer: RawAnswer | None = None
    error: CallError | None = None
    body_out = 0
    try:
        if needs_secret(version) and secret is None:
            raise CallError(CONNECTION_NOT_USABLE)
        if secret is not None:
            with registered(secret):
                answer = await _dispatch(
                    version, secret, arguments, policy, run_id, node_id, session
                )
                answer = _redacted(answer)
        else:
            answer = await _dispatch(version, secret, arguments, policy, run_id, node_id, session)
    except CallError as e:
        error = e
    ms = int((time.monotonic() - started) * 1000)
    if answer is not None:
        body_out = answer.bytes_out
    status = answer.status if answer else (error.status if error else None)
    bytes_in = answer.bytes_in if answer else (error.bytes_in if error else 0)
    return Outcome(answer, error, ms, body_out, bytes_in, status)


def _redacted(answer: RawAnswer) -> RawAnswer:
    return RawAnswer(
        answer.status,
        redact(answer.text),
        redact_json(answer.data),
        answer.is_json,
        answer.is_error,
        answer.bytes_out,
        answer.bytes_in,
    )


async def _dispatch(
    version: CustomToolVersionData,
    secret: SecretStr | None,
    arguments: dict[str, JsonValue],
    policy: GuardPolicy,
    run_id: str,
    node_id: str | None,
    session: Callable[[], McpSession] | None,
) -> RawAnswer:
    if version.endpoint.kind == "http":
        return await call_http(version, secret, arguments, policy, run_id=run_id, node_id=node_id)
    if session is None:
        raise CallError("connect_failed")
    return await _call_mcp(version, arguments, session())


async def _call_mcp(
    version: CustomToolVersionData, arguments: dict[str, JsonValue], mcp: McpSession
) -> RawAnswer:
    remote = version.remote_tool or ""
    if remote not in mcp.checked:
        listed = next((t for t in await mcp.list_tools() if t.name == remote), None)
        pinned = version.input_schema_sha256 or schema_digest(version.input_schema)
        if listed is None or schema_digest(listed.input_schema) != pinned:
            raise CallError(TOOL_CHANGED)
        mcp.checked.add(remote)
    result = await mcp.call_tool(remote, arguments, version.timeout_s)
    out = len(json.dumps(arguments, ensure_ascii=False).encode())
    if result.is_error:
        raise CallError(MCP_ERROR, mcp_error_text(result), status=200, bytes_in=result.bytes_in)
    data: JsonValue = result.data
    return RawAnswer(
        200,
        result.text,
        data,
        result.data is not None,
        bytes_out=out,
        bytes_in=result.bytes_in,
    )

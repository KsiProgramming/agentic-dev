"""The API's test of a version: one real call through the same code a run uses."""

from pydantic import BaseModel, Field, JsonValue, SecretStr

from agentic_runtime.custom_tools import (
    INPUT_INVALID,
    OUTPUT_INVALID,
    CustomToolVersionData,
)
from agentic_secrets.redact import redact

from .call import MCP_ERROR, perform
from .errors import CallError
from .executor import _invalid, _output_problem  # pyright: ignore[reportPrivateUsage]
from .mcp import McpSession
from .net import GuardPolicy


class ProbeResult(BaseModel):
    """What a test call did. Nothing here is secret: the output is redacted."""

    ok: bool
    status: int | None = None
    ms: int = 0
    code: str | None = Field(default=None, description="The fixed error code, when it failed.")
    text: str = ""
    data: JsonValue = None
    input_valid: bool = True
    input_problem: str | None = None
    output_checked: bool = False
    output_valid: bool | None = None
    output_problem: str | None = None
    bytes_out: int = 0
    bytes_in: int = 0


async def probe_version(
    version: CustomToolVersionData,
    secret: SecretStr | None,
    arguments: dict[str, JsonValue],
    policy: GuardPolicy,
    run_label: str,
) -> ProbeResult:
    """Call `version` once with `arguments`. Arguments that do not match the input schema are
    reported and nothing is sent."""
    problem = _invalid(version, arguments)
    if problem is not None:
        return ProbeResult(
            ok=False,
            code=INPUT_INVALID,
            text=CallError(INPUT_INVALID, problem).text(),
            input_valid=False,
            input_problem=problem,
        )
    sessions: list[McpSession] = []

    def session() -> McpSession:
        if not sessions:
            sessions.append(McpSession(version.endpoint, secret, policy, run_id=run_label))
        return sessions[0]

    try:
        outcome = await perform(
            version, secret, arguments, policy, run_id=run_label, node_id=None, session=session
        )
    finally:
        for s in sessions:
            await s.aclose()
    if outcome.error is not None:
        return ProbeResult(
            ok=False,
            status=outcome.status,
            ms=outcome.ms,
            code=outcome.error.code,
            text=redact(outcome.error.text()),
            bytes_out=outcome.bytes_out,
            bytes_in=outcome.bytes_in,
        )
    answer = outcome.answer
    assert answer is not None
    result = ProbeResult(
        ok=True,
        status=answer.status,
        ms=outcome.ms,
        text=answer.text,
        data=answer.data if answer.is_json else None,
        bytes_out=outcome.bytes_out,
        bytes_in=outcome.bytes_in,
    )
    if version.output_schema is not None:
        out_problem = _output_problem(version.output_schema, answer.is_json, answer.data)
        result.output_checked = True
        result.output_valid = out_problem is None
        result.output_problem = out_problem
        if out_problem is not None:
            result.ok = False
            result.code = OUTPUT_INVALID
    return result


__all__ = ["MCP_ERROR", "ProbeResult", "probe_version"]

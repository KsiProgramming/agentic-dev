"""`CustomToolExecutor`: the `ToolExecutor` that serves a run's pinned user tools (15.4).

Every call goes through the guarded client (`agentic_tools.custom.net`). A tool that writes has a
platform-built plan (`plan: true`), and its result carries what was actually sent so the engine
can compare it with the plan. Errors are `<code>: <fixed message>` with the fixed codes of
`agentic_runtime.custom_tools`, so the engine can read the code.
"""

import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Final, cast
from urllib.parse import urlsplit

from pydantic import JsonValue, SecretStr

from agentic_runtime.custom_tools import (
    INPUT_INVALID,
    OUTPUT_INVALID,
    UNKNOWN_TOOL,
    CustomToolVersionData,
    PinnedCustomTools,
    ToolEndpoint,
    arguments_digest,
)
from agentic_runtime.plans import (
    ENGINE_ONLY_ARGS,
    EXPECT_ARG,
    PLAN_ARG,
    STALE_PREFIX,
    PlanTarget,
    WritePlan,
)
from agentic_runtime.tools import ToolDefinition, ToolOutput
from agentic_secrets.redact import redact_json

from .call import MCP_ERROR, Outcome, needs_secret, perform
from .errors import CallError
from .http import version_url
from .mcp import McpSession
from .net import GuardPolicy

log = logging.getLogger("agentic_tools.custom")

INTENT_ARG: Final = "description"
INTENT_MAX_LENGTH: Final = 80
INTENT_HELP: Final = (
    "Why you make this call, in under 10 words (e.g. 'Read the frontend config'). "
    "Shown to the people following the run."
)

type SecretLookup = Callable[[str], Awaitable[SecretStr | None]]
type RequestHook = Callable[
    [str | None, str, dict[str, JsonValue], dict[str, JsonValue]], Awaitable[None]
]
type McpSessionFactory = Callable[[ToolEndpoint, SecretStr | None, str], McpSession]


def _default_mcp(policy: GuardPolicy) -> McpSessionFactory:
    def make(endpoint: ToolEndpoint, secret: SecretStr | None, run_id: str) -> McpSession:
        return McpSession(endpoint, secret, policy, run_id=run_id)

    return make


class CustomToolExecutor:
    """Runs the user tools a run is pinned to. `secrets` returns a connection's secret by its
    id; `on_request` is told of every call (sizes, status and time, never content)."""

    def __init__(
        self,
        pins: PinnedCustomTools,
        run_id: str,
        secrets: SecretLookup,
        policy: GuardPolicy,
        on_request: RequestHook | None = None,
        mcp_client_factory: McpSessionFactory | None = None,
    ) -> None:
        self._pins = pins
        self._run_id = run_id
        self._secrets = secrets
        self._policy = policy
        self._on_request = on_request
        self._mcp_factory = mcp_client_factory or _default_mcp(policy)
        self._sessions: dict[str, McpSession] = {}

    def definitions(self) -> Sequence[ToolDefinition]:
        return [_definition(v) for v in self._pins.versions()]

    async def aclose(self) -> None:
        """Close the MCP sessions this run opened."""
        sessions, self._sessions = list(self._sessions.values()), {}
        for session in sessions:
            try:
                await session.aclose()
            except Exception:
                log.debug("closing an MCP session failed", exc_info=True)

    async def call(
        self, name: str, arguments: dict[str, JsonValue], *, node_id: str | None = None
    ) -> ToolOutput:
        version = self._pins.get(name)
        if version is None:
            return _error(CallError(UNKNOWN_TOOL))
        plan_mode = arguments.get(PLAN_ARG) is True
        expect = arguments.get(EXPECT_ARG)
        sent = {k: v for k, v in arguments.items() if k not in ENGINE_ONLY_ARGS}
        if INTENT_ARG not in _schema_properties(version):
            sent.pop(INTENT_ARG, None)
        if problem := _invalid(version, sent):
            return _error(CallError(INPUT_INVALID, problem))
        if plan_mode:
            return _plan(version, sent)
        if isinstance(expect, dict):
            stale = _stale(version, expect)
            if stale is not None:
                return ToolOutput(text=f"{STALE_PREFIX}: {stale}", is_error=True)
        secret: SecretStr | None = None
        if needs_secret(version):
            secret = await self._secrets(version.endpoint.connection_id)
        outcome = await perform(
            version,
            secret,
            sent,
            self._policy,
            run_id=self._run_id,
            node_id=node_id,
            session=lambda: self._session(version, secret),
        )
        result = self._result(version, sent, outcome)
        await self._report(node_id, name, arguments, version, outcome)
        return result

    def _session(self, version: CustomToolVersionData, secret: SecretStr | None) -> McpSession:
        key = version.endpoint.connection_id
        if key not in self._sessions:
            self._sessions[key] = self._mcp_factory(version.endpoint, secret, self._run_id)
        return self._sessions[key]

    def _result(
        self, version: CustomToolVersionData, sent: dict[str, JsonValue], outcome: Outcome
    ) -> ToolOutput:
        if outcome.error is not None:
            if outcome.error.code == MCP_ERROR:
                return ToolOutput(text=outcome.error.text(), is_error=True)
            return _error(outcome.error)
        answer = outcome.answer
        assert answer is not None
        response: JsonValue = answer.data if answer.is_json else None
        if version.output_schema is not None:
            problem = _output_problem(version.output_schema, answer.is_json, response)
            if problem is not None:
                return _error(CallError(OUTPUT_INVALID, problem))
        data: dict[str, JsonValue] | None
        if version.writes:
            data = {
                "tool": version.name,
                "version": version.version,
                "url": version_url(version),
                "method": "tools/call" if version.endpoint.kind == "mcp" else "POST",
                "arguments_sha256": arguments_digest(sent),
                "status": answer.status or 200,
                "response": response,
            }
        elif answer.is_json:
            data = response if isinstance(response, dict) else {"value": response}
        else:
            data = None
        return ToolOutput(text=answer.text, data=data)

    async def _report(
        self,
        node_id: str | None,
        name: str,
        arguments: dict[str, JsonValue],
        version: CustomToolVersionData,
        outcome: Outcome,
    ) -> None:
        if self._on_request is None:
            return
        url = urlsplit(version.endpoint.base_url)
        mcp = version.endpoint.kind == "mcp"
        info: dict[str, JsonValue] = {
            "tool": version.name,
            "version": version.version,
            "connection": version.endpoint.connection_id,
            "kind": version.endpoint.kind,
            "method": "tools/call" if mcp else "POST",
            "host": url.hostname or "",
            "path": (version.remote_tool or "") if mcp else (urlsplit(version_url(version)).path),
            "status": outcome.status,
            "ms": outcome.ms,
            "bytes_out": outcome.bytes_out,
            "bytes_in": outcome.bytes_in,
        }
        try:
            await self._on_request(node_id, name, arguments, info)
        except Exception:
            log.warning("reporting a custom tool request failed", exc_info=True)


def _schema_properties(version: CustomToolVersionData) -> Mapping[str, JsonValue]:
    props = version.input_schema.get("properties")
    return cast(Mapping[str, JsonValue], props) if isinstance(props, dict) else {}


def _definition(version: CustomToolVersionData) -> ToolDefinition:
    schema = json.loads(json.dumps(version.input_schema))
    if INTENT_ARG not in _schema_properties(version):
        properties = schema.setdefault("properties", {})
        properties[INTENT_ARG] = {
            "type": "string",
            "maxLength": INTENT_MAX_LENGTH,
            "description": INTENT_HELP,
        }
    return ToolDefinition(
        name=version.name,
        description=version.description,
        input_schema=cast(dict[str, JsonValue], schema),
    )


def _invalid(version: CustomToolVersionData, arguments: dict[str, JsonValue]) -> str | None:
    return _invalid_arguments(version.input_schema, arguments)


def _invalid_arguments(schema: dict[str, JsonValue], arguments: dict[str, JsonValue]) -> str | None:
    from agentic_engine.ports import check_value

    errors = check_value(schema, arguments)
    if not errors:
        return None
    return "; ".join(f"{e.pointer or '(arguments)'}: {e.message}" for e in errors)[:300]


def _output_problem(schema: dict[str, JsonValue], is_json: bool, value: JsonValue) -> str | None:
    from agentic_engine.ports import check_value

    if not is_json:
        return "the answer is not JSON"
    errors = check_value(schema, value)
    if not errors:
        return None
    return "; ".join(f"{e.pointer or '(answer)'}: {e.message}" for e in errors)[:300]


def _error(error: CallError) -> ToolOutput:
    return ToolOutput(text=error.text(), is_error=True)


def _stale(version: CustomToolVersionData, expect: Mapping[str, Any]) -> str | None:
    if expect.get("version") != version.version:
        return f"{version.name} is now version {version.version}, not {expect.get('version')}"
    if expect.get("url") != version_url(version):
        return f"{version.name} now calls another URL"
    return None


def _target_host(version: CustomToolVersionData) -> str:
    return urlsplit(version.endpoint.base_url).hostname or version.endpoint.base_url


def _plan(version: CustomToolVersionData, sent: dict[str, JsonValue]) -> ToolOutput:
    """The plan of a call, worked out without calling anything."""
    url = version_url(version)
    mcp = version.endpoint.kind == "mcp"
    method = "tools/call" if mcp else "POST"
    what = f"tools/call {version.remote_tool} on {url}" if mcp else f"POST {url}"
    summary = f"Call `{version.name}` v{version.version}: {what}"
    shown = json.dumps(redact_json(sent), indent=2, ensure_ascii=False, sort_keys=True)
    fields: dict[str, JsonValue] = {
        "tool": version.name,
        "version": version.version,
        "url": url,
        "method": method,
        "arguments_sha256": arguments_digest(sent),
    }
    if mcp:
        fields["remote_tool"] = version.remote_tool
    plan = WritePlan(
        tool=version.name,
        action="call_tool",
        summary=summary,
        target=PlanTarget(kind="tool", label=_target_host(version)),
        fields=fields,
        body=f"```json\n{shown}\n```",
        expect={"version": version.version, "url": url},
    )
    return ToolOutput(text=summary, data=cast(dict[str, JsonValue], plan.model_dump(mode="json")))

"""One live MCP session of the explorer (15.8).

It shares `McpSession`'s task-owned connection (the guarded client, one task that opens and closes
the SDK's transports, a job queue) and adds what an explorer needs: every JSON-RPC message is
recorded on the transport's streams (`ExchangeLog`), the server's notification stream stays open
for as long as the session, and the session is closed on the server when it ends.

The platform gives a server nothing: no sampling, roots or elicitation capability is declared, and
an action during which the server asked for one fails with `client_request_refused`. Everything a
server says is redacted of the connection's secret and is data."""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, Final, Literal, cast

import httpx2
import mcp_types as types
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from mcp.shared.message import SessionMessage
from mcp.shared.uri_template import UriTemplate
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import BaseModel, Field, JsonValue, SecretStr, TypeAdapter

from agentic_runtime.custom_tools import (
    CLIENT_REQUEST_REFUSED,
    CONNECT_FAILED,
    INPUT_INVALID,
    OUTPUT_INVALID,
    REMOTE_TOOL_NOT_LISTED,
    RESPONSE_CAP,
    RESPONSE_TOO_LARGE,
    TIMEOUT,
    TIMEOUT_DEFAULT_S,
    TIMEOUT_MAX_S,
    ToolEndpoint,
)
from agentic_secrets.redact import redact, redact_json

from .call import MCP_ERROR
from .errors import CallError
from .exchanges import ExchangeLog
from .executor import _invalid_arguments, _output_problem  # pyright: ignore[reportPrivateUsage]
from .mcp import McpSession
from .net import GuardedTransport, GuardPolicy, guarded_client
from .probe import ProbeResult

log = logging.getLogger("agentic_tools.custom.explorer")

WRITE_NOT_CONFIRMED: Final = "write_not_confirmed"
_PAGE_CAP: Final = 50
_LISTEN_ACK_S: Final = 5.0
_STREAM_WAIT_S: Final = 3.0
_STREAM_GONE_S: Final = 3.0
_ERROR_TEXT_CAP: Final = 2_000
_LOG_LEVEL: Final = "debug"
_CALL_RESULT: TypeAdapter[types.CallToolResult | types.InputRequiredResult] = TypeAdapter(
    types.CallToolResult | types.InputRequiredResult
)


# What a server lists and answers ------------------------------------------------------------------


class ExplorerCapabilities(BaseModel):
    tools: bool
    resources: bool
    prompts: bool
    logging: bool
    completions: bool


class ExplorerServer(BaseModel):
    """What the server said when the session connected."""

    name: str | None
    title: str | None
    version: str | None
    instructions: str | None
    protocol_version: str
    capabilities: ExplorerCapabilities


class ExplorerTool(BaseModel):
    name: str
    title: str | None = None
    description: str | None = None
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None = None
    annotations: dict[str, JsonValue] | None = None


class ExplorerResource(BaseModel):
    uri: str
    name: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None
    size: int | None = None


class ExplorerTemplate(BaseModel):
    uri_template: str
    name: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None
    variables: list[str] = Field(description="The template's variables, in order.")


class ExplorerArgument(BaseModel):
    name: str
    description: str | None = None
    required: bool = False


class ExplorerPrompt(BaseModel):
    name: str
    title: str | None = None
    description: str | None = None
    arguments: list[ExplorerArgument] = Field(default_factory=list[ExplorerArgument])


class ResourceContent(BaseModel):
    """One content of a read resource. A binary one has only its type and size."""

    uri: str
    mime_type: str | None = None
    text: str | None = None
    binary: bool = False
    size: int


class ResourceRead(BaseModel):
    contents: list[ResourceContent]


class PromptMessageOut(BaseModel):
    role: Literal["user", "assistant"]
    type: str = Field(description="`text`, `image`, `audio`, `resource` or `resource_link`.")
    text: str | None = None
    mime_type: str | None = None
    uri: str | None = None
    size: int | None = Field(default=None, description="Of binary content, in bytes.")


class PromptRendered(BaseModel):
    description: str | None = None
    messages: list[PromptMessageOut]


class PingResult(BaseModel):
    ok: bool
    method: Literal["ping", "server/discover"]
    ms: int
    code: str | None = None
    text: str | None = None


# The recorded transport ---------------------------------------------------------------------


class _Read:
    """The transport's read stream, telling the log every message."""

    def __init__(self, inner: Any, log: ExchangeLog) -> None:
        self._inner = inner
        self._log = log

    @property
    def last_context(self) -> Any:
        return getattr(self._inner, "last_context", None)

    def __aiter__(self) -> "_Read":
        return self

    async def __anext__(self) -> Any:
        item = await self._inner.__anext__()
        _record(self._log.received, item)
        return item

    async def receive(self) -> Any:
        item = await self._inner.receive()
        _record(self._log.received, item)
        return item

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> "_Read":
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._inner.__aexit__(*exc)


class _Write:
    def __init__(self, inner: Any, log: ExchangeLog) -> None:
        self._inner = inner
        self._log = log

    async def send(self, item: Any) -> None:
        _record(self._log.sent, item)
        await self._inner.send(item)

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> "_Write":
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._inner.__aexit__(*exc)


def _record(to: Callable[[dict[str, Any]], None], item: object) -> None:
    if not isinstance(item, SessionMessage):
        return
    try:
        to(item.message.model_dump(by_alias=True, mode="json", exclude_unset=True))
    except Exception:  # the History must never break the session
        log.warning("an MCP message could not be recorded", exc_info=True)


# The session --------------------------------------------------------------------------------


class ExplorerSession(McpSession):
    """One explorer's session with one server. `open` connects, `aclose` ends it (on the server
    too). Its calls raise `CallError` with fixed codes."""

    def __init__(
        self,
        endpoint: ToolEndpoint,
        secret: SecretStr | None,
        policy: GuardPolicy,
        *,
        mode: str = "auto",
        timeout_s: float = TIMEOUT_DEFAULT_S,
    ) -> None:
        super().__init__(endpoint, secret, policy, run_id="explorer", timeout_s=timeout_s)
        self._mode = mode
        self.log = ExchangeLog()
        self.server: ExplorerServer | None = None
        self.notification_stream = False
        """Whether the server's notifications between requests can arrive."""
        self.on_lost: Callable[[], None] | None = None
        """Called when the connection ends without `aclose`."""
        self._closing = False
        self._client: Client | None = None
        self._transport: GuardedTransport | None = None
        self._streams = 0
        self._stream_answered = asyncio.Event()
        self._tools: dict[str, ExplorerTool] = {}

    # Connecting ------------------------------------------------------------------------------

    async def open(self) -> ExplorerServer:
        await self._ensure_open()
        assert self.server is not None
        return self.server

    async def aclose(self) -> None:
        self._closing = True
        await super().aclose()

    async def _ensure_open(self) -> None:
        # A closed session is never opened again behind its owner's back.
        if self._closing:
            raise CallError(CONNECT_FAILED)
        await super()._ensure_open()

    async def _run(self, ready: asyncio.Future[None]) -> None:
        try:
            await super()._run(ready)
        finally:
            if not self._closing and ready.done() and ready.exception() is None:
                self._lost()

    def _lost(self) -> None:
        if not self._closing and self.on_lost is not None:
            self._closing = True
            self.on_lost()

    def _guarded_client(
        self, headers: dict[str, str]
    ) -> tuple[httpx2.AsyncClient, GuardedTransport]:
        return guarded_client(
            self._policy,
            timeout_s=TIMEOUT_MAX_S,
            headers=headers,
            long_lived=_long_lived,
            on_stream=self._stream_changed,
        )

    def _mcp_client(self, client: httpx2.AsyncClient) -> Client:
        @asynccontextmanager
        async def recorded() -> AsyncGenerator[tuple[Any, Any]]:
            transport = streamable_http_client(
                self._endpoint.base_url, http_client=client, terminate_on_close=True
            )
            async with transport as (read, write):
                yield _Read(read, self.log), _Write(write, self.log)

        return Client(
            recorded(),
            mode=self._mode,
            cache=None,
            read_timeout_seconds=TIMEOUT_MAX_S,
            log_level=_LOG_LEVEL,
        )

    def _stream_changed(self, open_: bool | None) -> None:
        self._stream_answered.set()
        if open_ is None:  # refused: nothing opened, so nothing to count
            return
        self._streams += 1 if open_ else -1
        if open_:
            self._set_stream(True)
        elif self.notification_stream:
            # The SDK reconnects a dropped stream after a moment: only a stream that stays
            # gone is lost.
            asyncio.get_running_loop().call_later(_STREAM_GONE_S, self._check_stream)

    def _check_stream(self) -> None:
        if self._streams <= 0 and not self._closing:
            self._set_stream(False)

    def _set_stream(self, open_: bool) -> None:
        if open_ != self.notification_stream:
            self.notification_stream = open_
            self.log.bump()

    async def _connected(
        self, stack: AsyncExitStack, mcp: Client, transport: GuardedTransport
    ) -> None:
        self._client = mcp
        self._transport = transport
        info = mcp.server_info
        capabilities = mcp.server_capabilities
        self.server = ExplorerServer(
            name=redact(info.name) if info else None,
            title=redact(info.title) if info and info.title else None,
            version=redact(info.version) if info else None,
            instructions=redact(mcp.instructions) if mcp.instructions else None,
            protocol_version=mcp.protocol_version,
            capabilities=ExplorerCapabilities(
                tools=capabilities.tools is not None,
                resources=capabilities.resources is not None,
                prompts=capabilities.prompts is not None,
                logging=capabilities.logging is not None,
                completions=capabilities.completions is not None,
            ),
        )
        if mcp.protocol_version in MODERN_PROTOCOL_VERSIONS:
            self.log.modern = True
            await self._listen(stack, mcp)
        elif transport.session_issued:
            # The SDK opens the GET stream on its own after the handshake.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_STREAM_WAIT_S):
                    await self._stream_answered.wait()

    async def _listen(self, stack: AsyncExitStack, mcp: Client) -> None:
        """`subscriptions/listen` for the list changes, held until the session closes."""
        try:
            async with asyncio.timeout(_LISTEN_ACK_S):
                subscription = await stack.enter_async_context(
                    mcp.listen(
                        tools_list_changed=True,
                        prompts_list_changed=True,
                        resources_list_changed=True,
                    )
                )
        except Exception as e:  # the server has no such stream; requests still work
            log.debug("no notification stream: %s", type(e).__name__)
            self._set_stream(False)
            return
        self._set_stream(True)

        async def drain() -> None:
            # The messages are recorded on the transport; this only sees the stream end.
            try:
                async for _ in subscription:
                    pass
            except Exception as e:
                log.debug("notification stream lost: %s", type(e).__name__)
            if not self._closing:
                self._set_stream(False)

        task = asyncio.create_task(drain())

        async def stop() -> None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        stack.push_async_callback(stop)

    # Actions ---------------------------------------------------------------------------------

    def _describe(self, error: BaseException, transport: GuardedTransport) -> CallError:
        self.log.fail_pending()
        return super()._describe(error, transport)

    async def _action[T](
        self, work: Callable[[Client], Awaitable[T]], timeout_s: float | None = None
    ) -> T:
        """Run `work` in the session's task and turn what went wrong into a fixed code."""

        async def job(mcp: Client) -> T:
            refusals = self.log.refusals
            transport = self._transport
            assert transport is not None
            try:
                result = await work(mcp)
            except MCPError as e:
                if self.log.refusals > refusals:
                    raise CallError(CLIENT_REQUEST_REFUSED) from e
                if transport.error is not None:
                    raise transport.error from e
                if e.message == "Session terminated":
                    self._lost()
                    raise CallError(CONNECT_FAILED) from e
                if e.code == types.REQUEST_TIMEOUT:
                    raise CallError(TIMEOUT) from e
                if e.code == types.CONNECTION_CLOSED:
                    raise CallError(CONNECT_FAILED) from e
                raise CallError(MCP_ERROR, redact(e.message)[:_ERROR_TEXT_CAP]) from e
            if self.log.refusals > refusals:
                raise CallError(CLIENT_REQUEST_REFUSED)
            return result

        return cast(T, await self._submit(job, timeout_s or self._timeout_s))

    async def ping(self) -> PingResult:
        """`ping` on a handshake server. 2026-07-28 removed it, so there `server/discover` is
        timed, and the answer says which was used."""
        assert self.server is not None
        modern = self.server.protocol_version in MODERN_PROTOCOL_VERSIONS
        method: Literal["ping", "server/discover"] = "server/discover" if modern else "ping"

        async def work(mcp: Client) -> int:
            loop = asyncio.get_running_loop()
            started = loop.time()
            if modern:
                await mcp.session.send_discover(mcp.protocol_version)
            else:
                await mcp.session.send_ping()  # pyright: ignore[reportDeprecated]
            return int((loop.time() - started) * 1000)

        started = asyncio.get_running_loop().time()
        try:
            ms = await self._action(work)
        except CallError as e:
            ms = int((asyncio.get_running_loop().time() - started) * 1000)
            return PingResult(ok=False, method=method, ms=ms, code=e.code, text=e.text())
        return PingResult(ok=True, method=method, ms=ms)

    async def _pages(
        self,
        fetch: Callable[[Client, types.PaginatedRequestParams], Awaitable[Any]],
        items: Callable[[Any], list[Any]],
    ) -> list[Any]:
        async def work(mcp: Client) -> list[Any]:
            found: list[Any] = []
            cursor: str | None = None
            for _ in range(_PAGE_CAP):
                page = await fetch(mcp, types.PaginatedRequestParams(cursor=cursor))
                found.extend(items(page))
                if not (cursor := page.next_cursor):
                    break
            return found

        return await self._action(work)

    async def tools(self) -> list[ExplorerTool]:
        listed = await self._pages(
            lambda m, p: m.session.list_tools(params=p), lambda page: page.tools
        )
        found = [
            ExplorerTool(
                name=redact(t.name),
                title=redact(t.title) if t.title else None,
                description=redact(t.description) if t.description else None,
                input_schema=_clean(t.input_schema),
                output_schema=_clean(t.output_schema) if t.output_schema is not None else None,
                annotations=_dump(t.annotations),
            )
            for t in cast(list[types.Tool], listed)
        ]
        self._tools = {t.name: t for t in found}
        return found

    async def resources(self) -> list[ExplorerResource]:
        listed = await self._pages(
            lambda m, p: m.session.list_resources(params=p), lambda page: page.resources
        )
        return [
            ExplorerResource(
                uri=redact(str(r.uri)),
                name=redact(r.name),
                title=redact(r.title) if r.title else None,
                description=redact(r.description) if r.description else None,
                mime_type=_redacted(r.mime_type),
                size=r.size,
            )
            for r in cast(list[types.Resource], listed)
        ]

    async def resource_templates(self) -> list[ExplorerTemplate]:
        listed = await self._pages(
            lambda m, p: m.session.list_resource_templates(params=p),
            lambda page: page.resource_templates,
        )
        return [
            ExplorerTemplate(
                uri_template=redact(t.uri_template),
                name=redact(t.name),
                title=redact(t.title) if t.title else None,
                description=redact(t.description) if t.description else None,
                mime_type=_redacted(t.mime_type),
                variables=_variables(redact(t.uri_template)),
            )
            for t in cast(list[types.ResourceTemplate], listed)
        ]

    async def prompts(self) -> list[ExplorerPrompt]:
        listed = await self._pages(
            lambda m, p: m.session.list_prompts(params=p), lambda page: page.prompts
        )
        return [
            ExplorerPrompt(
                name=redact(p.name),
                title=redact(p.title) if p.title else None,
                description=redact(p.description) if p.description else None,
                arguments=[
                    ExplorerArgument(
                        name=redact(a.name),
                        description=redact(a.description) if a.description else None,
                        required=bool(a.required),
                    )
                    for a in p.arguments or []
                ],
            )
            for p in cast(list[types.Prompt], listed)
        ]

    async def read_resource(self, uri: str) -> ResourceRead:
        async def work(mcp: Client) -> ResourceRead:
            result = await mcp.session.read_resource(uri, allow_input_required=True)
            if isinstance(result, types.InputRequiredResult):
                raise CallError(CLIENT_REQUEST_REFUSED)
            contents = [_content(c) for c in result.contents]
            _cap(sum(c.size for c in contents))
            return ResourceRead(contents=contents)

        return await self._action(work)

    async def get_prompt(self, name: str, arguments: Mapping[str, str]) -> PromptRendered:
        async def work(mcp: Client) -> PromptRendered:
            result = await mcp.session.get_prompt(name, dict(arguments), allow_input_required=True)
            if isinstance(result, types.InputRequiredResult):
                raise CallError(CLIENT_REQUEST_REFUSED)
            messages = [_message(m) for m in result.messages]
            _cap(sum(len(m.text or "") for m in messages))
            return PromptRendered(
                description=redact(result.description) if result.description else None,
                messages=messages,
            )

        return await self._action(work)

    async def try_tool(
        self,
        name: str,
        arguments: dict[str, JsonValue],
        *,
        confirm: bool,
        timeout_s: float = TIMEOUT_MAX_S,
    ) -> ProbeResult:
        """Call a tool as 15.7's Test does. Arguments that do not match the input schema are
        reported and nothing is sent; a tool that does not say it is read-only needs `confirm`
        (`write_not_confirmed`)."""
        # Read again every time: whether to ask for confirmation is decided from what the server
        # says now, not from what it said when the page listed its tools.
        await self.tools()
        tool = self._tools.get(name)
        if tool is None:
            raise CallError(REMOTE_TOOL_NOT_LISTED)
        problem = _checked(lambda: _invalid_arguments(tool.input_schema, arguments), "input")
        if problem is not None:
            return ProbeResult(
                ok=False,
                code=INPUT_INVALID,
                text=CallError(INPUT_INVALID, problem).text(),
                input_valid=False,
                input_problem=problem,
            )
        if not read_only(tool.annotations) and not confirm:
            raise CallError(WRITE_NOT_CONFIRMED)

        async def work(mcp: Client) -> types.CallToolResult:
            async def on_progress(
                progress: float, total: float | None, message: str | None
            ) -> None:
                return None  # recorded on the transport; this asks the server to send it

            result = await mcp.session.send_request(
                types.CallToolRequest(
                    params=types.CallToolRequestParams(name=name, arguments=dict(arguments))
                ),
                _CALL_RESULT,
                progress_callback=on_progress,
            )
            if isinstance(result, types.InputRequiredResult):
                raise CallError(CLIENT_REQUEST_REFUSED)
            return result

        loop = asyncio.get_running_loop()
        started = loop.time()
        sent = len(json.dumps(arguments, ensure_ascii=False).encode())
        try:
            result = await self._action(work, timeout_s)
        except CallError as e:
            return ProbeResult(
                ok=False,
                ms=int((loop.time() - started) * 1000),
                code=e.code,
                text=redact(e.text()),
                bytes_out=sent,
            )
        return _tool_result(tool, result, ms=int((loop.time() - started) * 1000), bytes_out=sent)


def _redacted(text: str | None) -> str | None:
    return None if text is None else redact(text)


def read_only(annotations: Mapping[str, JsonValue] | None) -> bool:
    return (annotations or {}).get("readOnlyHint") is True


def expand_template(template: str, values: Mapping[str, str]) -> str:
    """`template` (RFC 6570) with `values`. Raises `ValueError` for a template that cannot be
    read."""
    return UriTemplate.parse(template).expand(dict(values))


def _variables(template: str) -> list[str]:
    try:
        return list(UriTemplate.parse(template).variable_names)
    except ValueError:
        return []


def _checked(check: Callable[[], str | None], which: str) -> str | None:
    """`check`'s problem. A server's schema is not ours: one the checker cannot read is a
    problem too, not a crash."""
    try:
        return check()
    except Exception:
        return f"the tool's {which} schema cannot be checked"


def _long_lived(request: httpx2.Request) -> bool:
    return request.method == "GET" or request.headers.get("mcp-method") == "subscriptions/listen"


def _clean(value: Mapping[str, Any]) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], redact_json(cast(JsonValue, dict(value))))


def _dump(model: BaseModel | None) -> dict[str, JsonValue] | None:
    if model is None:
        return None
    return _clean(model.model_dump(mode="json", by_alias=True, exclude_none=True))


def _cap(size: int) -> None:
    if size > RESPONSE_CAP:
        raise CallError(RESPONSE_TOO_LARGE)


def _blob_size(data: str) -> int:
    return len(data) * 3 // 4 - data[-2:].count("=")


def _content(content: types.TextResourceContents | types.BlobResourceContents) -> ResourceContent:
    if isinstance(content, types.TextResourceContents):
        text = redact(content.text)
        return ResourceContent(
            uri=redact(str(content.uri)),
            mime_type=_redacted(content.mime_type),
            text=text,
            size=len(text.encode()),
        )
    return ResourceContent(
        uri=redact(str(content.uri)),
        mime_type=_redacted(content.mime_type),
        binary=True,
        size=_blob_size(content.blob),
    )


def _message(message: types.PromptMessage) -> PromptMessageOut:
    block = message.content
    role = message.role
    if isinstance(block, types.TextContent):
        return PromptMessageOut(role=role, type="text", text=redact(block.text))
    if isinstance(block, types.ImageContent | types.AudioContent):
        return PromptMessageOut(
            role=role,
            type=block.type,
            mime_type=_redacted(block.mime_type),
            size=_blob_size(block.data),
        )
    if isinstance(block, types.ResourceLink):
        return PromptMessageOut(
            role=role,
            type=block.type,
            uri=redact(str(block.uri)),
            mime_type=_redacted(block.mime_type),
        )
    inner = _content(block.resource)
    return PromptMessageOut(
        role=role,
        type=block.type,
        uri=inner.uri,
        mime_type=inner.mime_type,
        text=inner.text,
        size=inner.size if inner.binary else None,
    )


def _tool_result(
    tool: ExplorerTool, result: types.CallToolResult, *, ms: int, bytes_out: int
) -> ProbeResult:
    parts = [
        block.text if block.type == "text" else f"[{block.type} content omitted]"
        for block in result.content
    ]
    text = redact("\n".join(parts))
    structured = result.structured_content
    data: JsonValue = (
        redact_json(cast(JsonValue, structured)) if isinstance(structured, dict) else None
    )
    size = len(text) + (len(json.dumps(data)) if data is not None else 0)
    if size > RESPONSE_CAP:
        return ProbeResult(
            ok=False,
            ms=ms,
            code=RESPONSE_TOO_LARGE,
            text=CallError(RESPONSE_TOO_LARGE).text(),
            bytes_out=bytes_out,
            bytes_in=size,
        )
    out = ProbeResult(
        ok=not result.is_error,
        status=200,
        ms=ms,
        code=MCP_ERROR if result.is_error else None,
        text=text,
        data=data,
        bytes_out=bytes_out,
        bytes_in=size,
    )
    if not result.is_error and tool.output_schema is not None:
        schema = tool.output_schema
        try:
            problem = _output_problem(schema, data is not None, data)
        except Exception:  # the call has already run: an odd schema must not make it "fail"
            out.output_problem = "the tool's output schema cannot be checked"
            return out
        out.output_checked = True
        out.output_valid = problem is None
        out.output_problem = problem
        if problem is not None:
            out.ok = False
            out.code = OUTPUT_INVALID
    return out

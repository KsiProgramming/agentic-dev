"""A remote MCP user tool: `tools/list` at version create, `tools/call` at run time, over
streamable HTTP through the guarded client.

A session lives in a task of its own: the MCP SDK's transports hold task groups that must be
closed by the task that opened them, and the calls of a run come from different tasks.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, cast

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, JsonValue, SecretStr

from agentic_runtime.custom_tools import (
    CONNECT_FAILED,
    ERROR_BODY_CAP,
    REMOTE_TOOL_NOT_LISTED,
    RESPONSE_CAP,
    RESPONSE_TOO_LARGE,
    TIMEOUT,
    TIMEOUT_DEFAULT_S,
    TIMEOUT_MAX_S,
    ToolEndpoint,
)
from agentic_secrets.redact import redact, registered

from .errors import CallError
from .http import credential_headers
from .net import GuardedTransport, GuardPolicy, classify, guarded_client

log = logging.getLogger("agentic_tools.custom.mcp")

_LIST_PAGE_CAP = 50


class RemoteTool(BaseModel):
    """A tool as a server lists it."""

    name: str
    description: str | None = None
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None = None
    annotations: dict[str, JsonValue] | None = None


@dataclass(frozen=True)
class McpAnswer:
    """What `tools/call` returned, before redaction."""

    text: str
    data: dict[str, JsonValue] | None
    is_error: bool
    bytes_in: int


class McpSession:
    """One connection to a server, opened on first use and closed by `aclose`."""

    def __init__(
        self,
        endpoint: ToolEndpoint,
        secret: SecretStr | None,
        policy: GuardPolicy,
        *,
        run_id: str = "",
        timeout_s: float = TIMEOUT_DEFAULT_S,
    ) -> None:
        self._endpoint = endpoint
        self._secret = secret
        self._policy = policy
        self._run_id = run_id
        self._timeout_s = timeout_s
        self._queue: asyncio.Queue[_Job | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._ready: asyncio.Future[None] | None = None
        self.checked: set[str] = set()
        """The remote tools whose listing was checked for `tool_changed` on this connection."""
        self.bytes_in = 0

    def _guarded_client(
        self, headers: dict[str, str]
    ) -> tuple[httpx2.AsyncClient, GuardedTransport]:
        return guarded_client(self._policy, timeout_s=TIMEOUT_MAX_S, headers=headers)

    def _mcp_client(self, client: httpx2.AsyncClient) -> Client:
        return Client(
            streamable_http_client(
                self._endpoint.base_url, http_client=client, terminate_on_close=False
            ),
            read_timeout_seconds=TIMEOUT_MAX_S,
        )

    async def _connected(
        self, stack: AsyncExitStack, mcp: Client, transport: GuardedTransport
    ) -> None:
        """Runs in the session's task after the handshake, before the first job."""

    def _describe(self, error: BaseException, transport: GuardedTransport) -> CallError:
        """The fixed error of an exception a job raised."""
        return _wrap(error, transport)

    async def _ensure_open(self) -> None:
        if self._task is None:
            loop = asyncio.get_running_loop()
            self._ready = loop.create_future()
            self._task = asyncio.create_task(self._run(self._ready))
        assert self._ready is not None
        await asyncio.shield(self._ready)

    async def _run(self, ready: asyncio.Future[None]) -> None:
        headers = credential_headers(self._endpoint, self._secret)
        headers["Agentic-Run"] = self._run_id
        headers["Accept-Encoding"] = "identity"
        client, transport = self._guarded_client(headers)
        try:
            async with AsyncExitStack() as stack:
                if self._secret is not None:
                    stack.enter_context(registered(self._secret))
                await stack.enter_async_context(client)
                try:
                    async with asyncio.timeout(self._timeout_s):
                        mcp = await stack.enter_async_context(self._mcp_client(client))
                    await self._connected(stack, mcp, transport)
                except BaseException as e:
                    if isinstance(e, asyncio.CancelledError):
                        raise
                    raise _wrap(e, transport) from e
                if not ready.done():
                    ready.set_result(None)
                await self._serve(mcp, transport)
        except BaseException as e:
            if not ready.done():
                ready.set_exception(e if isinstance(e, CallError) else classify(e, transport))
            elif not isinstance(e, asyncio.CancelledError):
                log.debug("MCP session ended: %s", type(e).__name__)
            self._fail_pending(classify(e, transport))

    async def _serve(self, mcp: Client, transport: GuardedTransport) -> None:
        while (job := await self._queue.get()) is not None:
            if job.future.cancelled():
                continue
            transport.error = None
            try:
                async with asyncio.timeout(job.timeout_s):
                    result = await job.work(mcp)
            except TimeoutError:
                job.future.set_exception(CallError(TIMEOUT))
            except Exception as e:
                job.future.set_exception(self._describe(e, transport))
                transport.error = None
            except BaseException:
                # The session is torn down under the job: its caller must not wait for ever.
                if not job.future.done():
                    job.future.set_exception(CallError(CONNECT_FAILED))
                raise
            else:
                job.future.set_result(result)

    def _fail_pending(self, error: CallError) -> None:
        while not self._queue.empty():
            job = self._queue.get_nowait()
            if job is not None and not job.future.done():
                job.future.set_exception(error)

    async def _submit(self, work: Callable[[Client], Awaitable[Any]], timeout_s: float) -> Any:
        await self._ensure_open()
        if self._task is None or self._task.done():
            raise CallError(CONNECT_FAILED)
        loop = asyncio.get_running_loop()
        job = _Job(work, timeout_s, loop.create_future())
        await self._queue.put(job)
        try:
            return await job.future
        finally:
            if not job.future.done():
                job.future.cancel()

    async def list_tools(self, timeout_s: float | None = None) -> list[RemoteTool]:
        """Every tool the server lists."""

        async def work(mcp: Client) -> list[RemoteTool]:
            found: list[RemoteTool] = []
            cursor: str | None = None
            for _ in range(_LIST_PAGE_CAP):
                page = await mcp.list_tools(cursor=cursor)
                for tool in page.tools:
                    annotations = (
                        cast(
                            dict[str, JsonValue],
                            tool.annotations.model_dump(
                                mode="json", by_alias=True, exclude_none=True
                            ),
                        )
                        if tool.annotations is not None
                        else None
                    )
                    found.append(
                        RemoteTool(
                            name=tool.name,
                            description=tool.description,
                            input_schema=cast(dict[str, JsonValue], tool.input_schema),
                            output_schema=cast(dict[str, JsonValue] | None, tool.output_schema),
                            annotations=annotations,
                        )
                    )
                if not (cursor := page.next_cursor):
                    break
            return found

        return cast(list[RemoteTool], await self._submit(work, timeout_s or self._timeout_s))

    async def call_tool(
        self, remote_tool: str, arguments: dict[str, JsonValue], timeout_s: float | None = None
    ) -> McpAnswer:
        async def work(mcp: Client) -> McpAnswer:
            result = await mcp.call_tool(remote_tool, dict[str, Any](arguments))
            parts = [
                block.text if block.type == "text" else f"[{block.type} content omitted]"
                for block in result.content
            ]
            text = "\n".join(parts)
            structured = result.structured_content
            data = cast(dict[str, JsonValue], structured) if isinstance(structured, dict) else None
            size = len(text) + (len(str(data)) if data else 0)
            if size > RESPONSE_CAP:
                raise CallError(RESPONSE_TOO_LARGE)
            return McpAnswer(text, data, result.is_error, size)

        return cast(McpAnswer, await self._submit(work, timeout_s or self._timeout_s))

    async def aclose(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        await self._queue.put(None)
        try:
            await asyncio.wait_for(asyncio.shield(task), 5)
        except BaseException:
            task.cancel()
        finally:
            await asyncio.gather(task, return_exceptions=True)


@dataclass
class _Job:
    work: Callable[[Client], Awaitable[Any]]
    timeout_s: float
    future: asyncio.Future[Any]


def _wrap(error: BaseException, transport: GuardedTransport) -> CallError:
    if isinstance(error, CallError):
        return error
    subs: object = getattr(error, "exceptions", None)
    if isinstance(subs, tuple):
        for sub in cast(tuple[BaseException, ...], subs):
            wrapped = _wrap(sub, transport)
            if wrapped.code != CONNECT_FAILED:
                return wrapped
    return classify(error, transport)


async def list_remote_tools(
    endpoint: ToolEndpoint,
    secret: SecretStr | None,
    policy: GuardPolicy,
    *,
    timeout_s: float = TIMEOUT_DEFAULT_S,
) -> list[RemoteTool]:
    """Every tool the server lists, through the guarded client. Raises `CallError`."""
    session = McpSession(endpoint, secret, policy, timeout_s=timeout_s)
    try:
        return await session.list_tools()
    finally:
        await session.aclose()


async def list_remote_tool(
    endpoint: ToolEndpoint,
    secret: SecretStr | None,
    remote_tool: str,
    policy: GuardPolicy,
    *,
    timeout_s: float = TIMEOUT_DEFAULT_S,
) -> RemoteTool:
    """What the server lists for `remote_tool` (read when a version is created). Raises
    `CallError`: `remote_tool_not_listed` when the server does not list it."""
    for tool in await list_remote_tools(endpoint, secret, policy, timeout_s=timeout_s):
        if tool.name == remote_tool:
            return tool
    raise CallError(REMOTE_TOOL_NOT_LISTED)


def mcp_error_text(answer: McpAnswer) -> str:
    """The text of an MCP error result, redacted and capped like a 4xx body."""
    return redact(answer.text)[:ERROR_BODY_CAP]

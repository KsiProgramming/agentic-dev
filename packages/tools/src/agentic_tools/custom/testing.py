"""Helpers of the user tool tests, not used by the package itself: a stub HTTP endpoint on
loopback, a FastMCP server over streamable HTTP and builders of version data. Tests cannot import
a sibling module (importlib mode), so they live here."""

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import mcp_types as types
import uvicorn
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.prompts.base import AssistantMessage, Message, UserMessage
from mcp.server.mcpserver.resources import BinaryResource
from mcp.shared.exceptions import MCPError
from pydantic import JsonValue

from agentic_runtime.custom_tools import (
    CustomToolVersionData,
    PinnedCustomTools,
    ToolEndpoint,
    schema_digest,
)
from agentic_tools.custom import GuardPolicy, parse_allowed_networks

LOOPBACK = parse_allowed_networks("127.0.0.0/8")


def loopback_policy(**kw: Any) -> GuardPolicy:
    return GuardPolicy(LOOPBACK, **kw)


@dataclass
class Received:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


@dataclass
class Reply:
    status: int = 200
    body: bytes = b"{}"
    headers: dict[str, str] = field(default_factory=dict[str, str])
    content_type: str | None = "application/json"
    delay: float = 0
    chunked_unbounded: bool = False
    """Send the body with no Content-Length, then close."""
    parts: list[tuple[float, bytes]] | None = None
    """A streamed body: each part is sent after its delay, then the connection closes."""


type Handler = Callable[[Received], Reply]


class Stub:
    """A tiny HTTP/1.1 server: records every request, answers with `handler`."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[Received] = []
        self.port = 0
        self._server: asyncio.Server | None = None

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        headers = {
            k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)
        }
        length = int(headers.get("content-length", "0"))
        body = await reader.readexactly(length) if length else b""
        received = Received(method, path, headers, body)
        self.requests.append(received)
        reply = self.handler(received)
        if reply.delay:
            await asyncio.sleep(reply.delay)
        out = [f"HTTP/1.1 {reply.status} X".encode()]
        if reply.content_type:
            out.append(f"Content-Type: {reply.content_type}".encode())
        for k, v in reply.headers.items():
            out.append(f"{k}: {v}".encode())
        out.append(b"Connection: close")
        if reply.parts is not None:
            try:
                writer.write(b"\r\n".join(out) + b"\r\n\r\n")
                for delay, part in reply.parts:
                    await asyncio.sleep(delay)
                    writer.write(part)
                    await writer.drain()
            except ConnectionError:
                pass
            finally:
                writer.close()
            return
        if not reply.chunked_unbounded:
            out.append(f"Content-Length: {len(reply.body)}".encode())
        try:
            writer.write(b"\r\n".join(out) + b"\r\n\r\n" + reply.body)
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@asynccontextmanager
async def stub_server(handler: Handler | None = None) -> AsyncGenerator[Stub]:
    stub = Stub(handler or (lambda _r: Reply()))
    await stub.start()
    try:
        yield stub
    finally:
        await stub.stop()


@asynccontextmanager
async def mcp_server(
    server: MCPServer | Server[Any], *, stateless: bool = False
) -> AsyncGenerator[str]:
    """`server` over streamable HTTP on a free loopback port; yields its URL."""
    app = server.streamable_http_app(host="127.0.0.1", stateless_http=stateless)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    uv = uvicorn.Server(config)
    task = asyncio.create_task(uv.serve())
    for _ in range(200):
        if uv.started:
            break
        await asyncio.sleep(0.05)
    else:
        raise RuntimeError("the MCP stub did not start")
    port = uv.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        uv.should_exit = True
        await asyncio.wait_for(task, 10)


OBJECT_SCHEMA: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"q": {"type": "string"}},
    "required": ["q"],
    "additionalProperties": False,
}


def make_version(
    base_url: str,
    *,
    kind: str = "http",
    path: str | None = "/lookup",
    remote_tool: str | None = None,
    auth: str = "bearer",
    header_name: str | None = None,
    writes: bool = False,
    input_schema: dict[str, JsonValue] | None = None,
    output_schema: dict[str, JsonValue] | None = None,
    timeout_s: int = 5,
    tool_id: str = "owners",
    version: int = 1,
    input_schema_sha256: str = "",
    description: str = "Looks up an owner.",
) -> CustomToolVersionData:
    schema = input_schema or OBJECT_SCHEMA
    return CustomToolVersionData.model_validate(
        {
            "tool_id": tool_id,
            "version": version,
            "endpoint": ToolEndpoint.model_validate(
                {
                    "connection_id": "team-api",
                    "kind": kind,
                    "base_url": base_url,
                    "auth": auth,
                    "header_name": header_name,
                }
            ),
            "path": path if kind == "http" else None,
            "remote_tool": remote_tool,
            "description": description,
            "input_schema": schema,
            "output_schema": output_schema,
            "writes": writes,
            "reads_private": False,
            "reads_untrusted": False,
            "sends_out": writes,
            "timeout_s": timeout_s,
            "input_schema_sha256": input_schema_sha256 or schema_digest(schema),
        }
    )


def pins(*versions: CustomToolVersionData) -> PinnedCustomTools:
    return PinnedCustomTools(versions)


type SecretFn = Callable[[str], Awaitable[Any]]

# Stubs for the MCP explorer (15.8) -----------------------------------------------------------

BINARY = bytes(range(256)) * 4


def explorer_server(calls: list[str] | None = None, echo: str = "") -> MCPServer:
    """A server with tools (read-only and not), resources of each kind, a template, a prompt
    with arguments and a tool that makes it send notifications later. `echo` is put into
    answers, as a server that repeats a credential would."""
    called = calls if calls is not None else []
    server = MCPServer("explorer-stub", title="Explorer Stub", version="1.2.3")
    later: set[asyncio.Task[None]] = set()

    @server.tool(
        description=f"Who owns a path. {echo}",
        annotations=types.ToolAnnotations(read_only_hint=True),
    )
    def lookup(path: str, depth: int = 1) -> dict[str, str]:
        called.append("lookup")
        return {"owner": "platform", "path": path, "echo": echo}

    @server.tool(description="Post a note.")
    def post_note(title: str) -> str:
        called.append("post_note")
        return f"posted {title}"

    @server.tool(description="Scale.", annotations=types.ToolAnnotations(read_only_hint=True))
    def scale(factor: float) -> str:
        called.append("scale")
        return str(factor * 2)

    @server.tool(description="Fails.", annotations=types.ToolAnnotations(read_only_hint=True))
    def fails() -> str:
        raise ValueError(f"it broke {echo}")

    @server.tool(
        description="Announce a change after answering.",
        annotations=types.ToolAnnotations(read_only_hint=True),
    )
    async def announce(ctx: Context[Any, Any]) -> str:
        await ctx.report_progress(1, 2, "half")
        session = ctx.session

        async def send() -> None:
            await asyncio.sleep(0.3)
            await ctx.notify_tools_changed()  # 2026-07-28 streams
            with contextlib.suppress(Exception):
                await session.send_tool_list_changed()  # the handshake's GET stream

        task = asyncio.create_task(send())
        later.add(task)
        task.add_done_callback(later.discard)
        return "ok"

    @server.tool(
        description="Ask for sampling.", annotations=types.ToolAnnotations(read_only_hint=True)
    )
    async def ask_sampling(ctx: Context[Any, Any]) -> str:
        with contextlib.suppress(Exception):
            await ctx.session.create_message(  # pyright: ignore[reportDeprecated]
                messages=[
                    types.SamplingMessage(
                        role="user", content=types.TextContent(type="text", text="hi")
                    )
                ],
                max_tokens=5,
                related_request_id=ctx.request_id,
            )
        return "answered anyway"

    @server.tool(
        description="Ask for roots.", annotations=types.ToolAnnotations(read_only_hint=True)
    )
    async def ask_roots(ctx: Context[Any, Any]) -> str:
        with contextlib.suppress(Exception):
            await ctx.session.list_roots()  # pyright: ignore[reportDeprecated]
        return "answered anyway"

    @server.tool(description="Elicit.", annotations=types.ToolAnnotations(read_only_hint=True))
    async def ask_elicit(ctx: Context[Any, Any]) -> str:
        with contextlib.suppress(Exception):
            await ctx.session.elicit_form(
                "ok?",
                {"type": "object", "properties": {"ok": {"type": "boolean"}}},
                related_request_id=ctx.request_id,
            )
        return "answered anyway"

    @server.tool(description="Huge.", annotations=types.ToolAnnotations(read_only_hint=True))
    def huge() -> str:
        return "x" * 1_500_000

    @server.resource("text://readme", name="readme", mime_type="text/plain")
    def readme() -> str:
        return f"plain text {echo}"

    @server.resource("docs://guide", name="guide", mime_type="text/markdown")
    def guide() -> str:
        return "# Guide\n\n![x](http://evil.example/i.png) <script>alert(1)</script>"

    @server.resource("data://config", name="config", mime_type="application/json")
    def config() -> str:
        return '{"a": 1}'

    @server.resource("page://index", name="index", mime_type="text/html")
    def page() -> str:
        return "<h1>Hello</h1>"

    server.add_resource(
        BinaryResource(uri="bin://logo", name="logo", mime_type="image/png", data=BINARY)
    )

    @server.resource("notes://{topic}", name="note", mime_type="text/plain")
    def note(topic: str) -> str:
        return f"note about {topic}"

    @server.prompt(description="Review a change.")
    def review(area: str, tone: str = "kind") -> list[Message]:
        return [
            UserMessage(f"Review {area} in a {tone} way. {echo}"),
            AssistantMessage("I will."),
        ]

    return server


def paged_server() -> Server[Any]:
    """A low-level server whose tools come in two pages, with a tool that answers with an
    `input_required` result and one that answers `-32021`."""
    schema: dict[str, Any] = {"type": "object", "properties": {}}
    read_only = types.ToolAnnotations(read_only_hint=True)
    pages = {
        None: ["first", "needs_input"],
        "2": ["second", "missing_capability"],
    }

    async def on_list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        cursor = params.cursor if params else None
        return types.ListToolsResult(
            tools=[
                types.Tool(name=n, input_schema=schema, annotations=read_only)
                for n in pages[cursor]
            ],
            next_cursor="2" if cursor is None else None,
        )

    async def on_call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult | types.InputRequiredResult:
        if params.name == "needs_input":
            return types.InputRequiredResult(
                input_requests={"roots": types.ListRootsRequest()}, request_state="s"
            )
        if params.name == "missing_capability":
            raise MCPError(-32021, "Cannot request input 'sampling'")
        return types.CallToolResult(content=[types.TextContent(type="text", text=params.name)])

    return Server("paged", on_list_tools=on_list_tools, on_call_tool=on_call_tool)

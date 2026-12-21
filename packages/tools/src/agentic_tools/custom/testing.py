"""Helpers of the user tool tests, not used by the package itself: a stub HTTP endpoint on
loopback, a FastMCP server over streamable HTTP and builders of version data. Tests cannot import
a sibling module (importlib mode), so they live here."""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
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
async def mcp_server(server: MCPServer) -> AsyncGenerator[str]:
    """`server` over streamable HTTP on a free loopback port; yields its URL."""
    app = server.streamable_http_app(host="127.0.0.1")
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

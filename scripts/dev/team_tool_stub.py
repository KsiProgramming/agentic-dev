"""A local team service for trying user tools (15.4) by hand: two HTTP tools and the same two over
MCP, behind a bearer token.

    TEAM_TOOL_TOKEN=secret uv run python scripts/dev/team_tool_stub.py --port 8765

HTTP:  POST /owner {"path"}  and  POST /notes {"title", "body"}
MCP:   http://127.0.0.1:8765/mcp  with the tools `lookup_owner` and `post_release_note`
GET /received lists every call the service saw (with the Idempotency-Key and the Agentic-* headers
of the HTTP ones) and never the token: use it to check that a write happened once.

The platform refuses loopback addresses: start it with `USER_TOOLS_ALLOWED_NETWORKS=127.0.0.0/8`
(or the address the worker sees this host at). Plain http is allowed only inside those networks.
"""

import argparse
import json
import os
import sys
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

RECEIVED: list[dict[str, Any]] = []
OWNERS = {"docs": "team-docs", "api": "team-platform", "web": "team-frontend"}


def owner_of(path: str) -> dict[str, str]:
    top = path.strip("/").split("/", 1)[0]
    return {"path": path, "owner": OWNERS.get(top, "team-unknown")}


def build(token: str) -> Starlette:
    mcp = MCPServer("team")

    @mcp.tool(description="Who owns a path of the repo.")
    def lookup_owner(path: str) -> dict[str, str]:
        RECEIVED.append({"via": "mcp", "tool": "lookup_owner", "path": path})
        return owner_of(path)

    @mcp.tool(description="Post a release note.")
    def post_release_note(title: str, body: str) -> dict[str, str]:
        RECEIVED.append({"via": "mcp", "tool": "post_release_note", "title": title})
        return {"posted": title}

    async def owner(request: Request) -> Response:
        payload = await request.json()
        RECEIVED.append({"via": "http", "tool": "lookup_owner", **_seen(request, payload)})
        return JSONResponse(owner_of(str(payload.get("path", ""))))

    async def notes(request: Request) -> Response:
        payload = await request.json()
        RECEIVED.append({"via": "http", "tool": "post_release_note", **_seen(request, payload)})
        return JSONResponse({"posted": payload.get("title"), "id": len(RECEIVED)})

    async def received(_request: Request) -> Response:
        return JSONResponse(RECEIVED)

    mcp_app = mcp.streamable_http_app(host="0.0.0.0")
    app = Starlette(
        routes=[
            Route("/owner", owner, methods=["POST"]),
            Route("/notes", notes, methods=["POST"]),
            Route("/received", received),
            Mount("/", mcp_app),
        ],
        lifespan=mcp_app.router.lifespan_context,
    )

    async def guarded(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] != "/received":
            headers = dict(scope["headers"])
            if headers.get(b"authorization", b"").decode() != f"Bearer {token}":
                await JSONResponse({"error": "bad token"}, status_code=401)(scope, receive, send)
                return
        await app(scope, receive, send)

    return guarded  # type: ignore[return-value]


def _seen(request: Request, payload: Any) -> dict[str, Any]:
    keys = ("idempotency-key", "agentic-run", "agentic-node", "agentic-tool")
    return {
        "arguments": payload,
        "headers": {k: request.headers[k] for k in keys if k in request.headers},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="A local team service for trying user tools")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    token = os.environ.get("TEAM_TOOL_TOKEN")
    if not token:
        print("set TEAM_TOOL_TOKEN", file=sys.stderr)
        return 2
    print(json.dumps({"listening": f"{args.host}:{args.port}"}))
    uvicorn.run(build(token), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

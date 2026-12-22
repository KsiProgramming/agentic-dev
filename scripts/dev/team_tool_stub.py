"""A local team service for trying user tools (15.4) and the MCP explorer (15.8) by hand: two HTTP
tools and the same two over MCP, plus a read-only tool, resources, a template and a prompt,
behind a bearer token.

    TEAM_TOOL_TOKEN=secret uv run python scripts/dev/team_tool_stub.py --port 8765

HTTP:  POST /owner {"path"}  and  POST /notes {"title", "body"}
MCP:   http://127.0.0.1:8765/mcp  with the tools `lookup_owner`, `post_release_note` and the
       read-only `review_time` and `review_plan` (nested arguments, a table back); the resources
       `team://handbook` (Markdown), `team://owners` (JSON) and `team://logo` (binary), the
       template `team://owner/{area}` and the prompt `review_change`
POST /announce (same token) makes the MCP server tell open sessions its tool list changed, between
their requests (2026-07-28 sessions, which is what the explorer uses).
GET /received lists every call the service saw (with the Idempotency-Key and the Agentic-* headers
of the HTTP ones) and never the token: use it to check that a write happened once.

The platform refuses loopback addresses: start it with `USER_TOOLS_ALLOWED_NETWORKS=127.0.0.0/8`
(or the address the worker sees this host at). Plain http is allowed only inside those networks.
"""

import argparse
import json
import os
import sys
from datetime import date
from typing import Any

import mcp_types as types
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.prompts.base import Message, UserMessage
from mcp.server.mcpserver.resources import BinaryResource
from mcp.server.subscriptions import InMemorySubscriptionBus, ToolsListChanged
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

RECEIVED: list[dict[str, Any]] = []
OWNERS = {"docs": "team-docs", "api": "team-platform", "web": "team-frontend"}


def owner_of(path: str) -> dict[str, str]:
    top = path.strip("/").split("/", 1)[0]
    return {"path": path, "owner": OWNERS.get(top, "team-unknown")}


class ChangedFile(BaseModel):
    path: str
    lines: int = Field(description="Lines changed.")


class Reviewer(BaseModel):
    name: str
    team: str = "platform"


class ReviewStep(BaseModel):
    path: str
    owner: str
    minutes: float


class ReviewPlan(BaseModel):
    due: date | None
    reviewer: str | None
    steps: list[ReviewStep]


def build(token: str) -> Starlette:
    bus = InMemorySubscriptionBus()
    mcp = MCPServer(
        "team",
        title="Team service",
        version="1.0.0",
        instructions="Ask who owns a path before changing it.",
        subscriptions=bus,
    )

    @mcp.tool(description="Who owns a path of the repo.")
    def lookup_owner(path: str) -> dict[str, str]:
        RECEIVED.append({"via": "mcp", "tool": "lookup_owner", "path": path})
        return owner_of(path)

    @mcp.tool(description="Post a release note.")
    def post_release_note(title: str, body: str) -> dict[str, str]:
        RECEIVED.append({"via": "mcp", "tool": "post_release_note", "title": title})
        return {"posted": title}

    @mcp.tool(
        description="How long reviewing a change takes, in minutes.",
        annotations=types.ToolAnnotations(read_only_hint=True),
    )
    def review_time(lines: int, minutes_per_line: float = 0.2) -> dict[str, float]:
        RECEIVED.append({"via": "mcp", "tool": "review_time", "lines": lines})
        return {"minutes": lines * minutes_per_line}

    @mcp.tool(
        description="A review plan for some files: a nested form in the console, a table back.",
        annotations=types.ToolAnnotations(read_only_hint=True),
    )
    def review_plan(
        files: list[ChangedFile], due: date | None = None, reviewer: Reviewer | None = None
    ) -> ReviewPlan:
        RECEIVED.append({"via": "mcp", "tool": "review_plan", "files": len(files)})
        steps = [
            ReviewStep(path=f.path, owner=owner_of(f.path)["owner"], minutes=f.lines * 0.2)
            for f in files
        ]
        named = f"{reviewer.name} ({reviewer.team})" if reviewer else None
        return ReviewPlan(due=due, reviewer=named, steps=steps)

    @mcp.resource("team://handbook", name="handbook", mime_type="text/markdown")
    def handbook() -> str:
        return "# Handbook\n\nAsk the **owner** before a change.\n\n- docs\n- api\n- web\n"

    @mcp.resource("team://owners", name="owners", mime_type="application/json")
    def owners() -> str:
        return json.dumps(OWNERS)

    mcp.add_resource(
        BinaryResource(
            uri="team://logo", name="logo", mime_type="image/png", data=b"\x89PNG" + bytes(2000)
        )
    )

    @mcp.resource("team://owner/{area}", name="owner_of_area", mime_type="text/plain")
    def owner_of_area(area: str) -> str:
        return owner_of(area)["owner"]

    @mcp.prompt(description="Review a change to one area.")
    def review_change(area: str, focus: str = "correctness", lang: str = "") -> list[Message]:
        owner_team = owner_of(area)["owner"]
        answer = f" Answer in {lang}." if lang else ""
        return [
            UserMessage(f"Review the change to {area} for {focus}. {owner_team} owns it.{answer}")
        ]

    async def announce(_request: Request) -> Response:
        await bus.publish(ToolsListChanged())
        return JSONResponse({"announced": "tools"})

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
            Route("/announce", announce, methods=["POST"]),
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

"""The explorer's session (15.8) against stub servers, on both protocol generations: what it
lists and reads, what its History holds, and what a server can and cannot get from it."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest
from mcp import types
from pydantic import SecretStr

from agentic_runtime.custom_tools import RESPONSE_CAP, ToolEndpoint
from agentic_secrets.redact import REDACTED, registered
from agentic_tools.custom import CallError, ExplorerSession, GuardPolicy, expand_template
from agentic_tools.custom.exchanges import ExchangeLog
from agentic_tools.custom.explorer import ExplorerTool
from agentic_tools.custom.net import guarded_client
from agentic_tools.custom.testing import (
    BINARY,
    Received,
    Reply,
    explorer_server,
    loopback_policy,
    mcp_server,
    paged_server,
    stub_server,
)

MODES = ["legacy", "auto"]
SECRET = "s3cret-token-value-123456"


def endpoint(url: str) -> ToolEndpoint:
    return ToolEndpoint.model_validate(
        {"connection_id": "stub", "kind": "mcp", "base_url": url, "auth": "bearer"}
    )


@asynccontextmanager
async def explorer(
    server: Any, mode: str, *, secret: str = SECRET
) -> AsyncGenerator[ExplorerSession]:
    async with mcp_server(server) as url:
        session = ExplorerSession(endpoint(url), SecretStr(secret), loopback_policy(), mode=mode)
        try:
            await session.open()
            yield session
        finally:
            await session.aclose()


def methods(session: ExplorerSession) -> list[tuple[str, str]]:
    return [(e.direction, e.method) for e in session.log.all()]


async def until(condition: Any, seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


@pytest.mark.parametrize("mode", MODES)
async def test_lists_reads_renders_and_calls(mode: str) -> None:
    calls: list[str] = []
    async with explorer(explorer_server(calls), mode) as session:
        assert session.server is not None
        assert session.server.name == "explorer-stub"
        assert session.server.version == "1.2.3"
        assert session.server.protocol_version == (
            "2025-11-25" if mode == "legacy" else "2026-07-28"
        )
        assert session.server.capabilities.tools
        assert session.server.capabilities.resources
        assert session.server.capabilities.prompts

        tools = await session.tools()
        assert {"lookup", "post_note", "scale"} <= {t.name for t in tools}
        lookup = next(t for t in tools if t.name == "lookup")
        assert lookup.annotations == {"readOnlyHint": True}
        assert lookup.output_schema is not None

        resources = await session.resources()
        assert {r.uri for r in resources} >= {"text://readme", "bin://logo"}
        templates = await session.resource_templates()
        assert [(t.uri_template, t.variables) for t in templates] == [
            ("notes://{topic}", ["topic"])
        ]
        prompts = await session.prompts()
        assert [(p.name, [(a.name, a.required) for a in p.arguments]) for p in prompts] == [
            ("review", [("area", True), ("tone", False)])
        ]

        read = await session.read_resource("docs://guide")
        assert read.contents[0].mime_type == "text/markdown"
        assert read.contents[0].text is not None and read.contents[0].text.startswith("# Guide")
        binary = (await session.read_resource("bin://logo")).contents[0]
        assert binary.binary and binary.text is None and binary.size == len(BINARY)
        uri = expand_template("notes://{topic}", {"topic": "a b"})
        assert uri == "notes://a%20b"
        assert (await session.read_resource(uri)).contents[0].text == "note about a b"

        rendered = await session.get_prompt("review", {"area": "auth", "tone": "plain"})
        assert [(m.role, m.text and m.text.strip()) for m in rendered.messages] == [
            ("user", "Review auth in a plain way."),
            ("assistant", "I will."),
        ]

        result = await session.try_tool("lookup", {"path": "web"}, confirm=False)
        assert result.ok and result.output_checked and result.output_valid
        assert result.data == {"owner": "platform", "path": "web", "echo": ""}
        assert (await session.try_tool("scale", {"factor": 1.5}, confirm=False)).text == "3.0"
        failed = await session.try_tool("fails", {}, confirm=False)
        assert not failed.ok and failed.code == "mcp_error" and "fails" in failed.text


@pytest.mark.parametrize("mode", MODES)
async def test_a_tool_that_is_not_read_only_and_bad_arguments_send_nothing(mode: str) -> None:
    calls: list[str] = []
    async with explorer(explorer_server(calls), mode) as session:
        await session.tools()
        with pytest.raises(CallError) as refused:
            await session.try_tool("post_note", {"title": "t"}, confirm=False)
        assert refused.value.code == "write_not_confirmed"
        invalid = await session.try_tool("post_note", {"titel": "t"}, confirm=True)
        assert invalid.code == "input_invalid" and not invalid.input_valid
        assert calls == []
        assert ("client", "tools/call") not in methods(session)

        assert (await session.try_tool("post_note", {"title": "t"}, confirm=True)).ok
        assert calls == ["post_note"]
        with pytest.raises(CallError) as missing:
            await session.try_tool("nothing", {}, confirm=True)
        assert missing.value.code == "remote_tool_not_listed"


@pytest.mark.parametrize("mode", MODES)
async def test_the_history_holds_every_message_and_never_the_secret(mode: str) -> None:
    async with explorer(explorer_server(echo=SECRET), mode) as session:
        await session.tools()
        read = await session.read_resource("text://readme")
        rendered = await session.get_prompt("review", {"area": "x"})
        result = await session.try_tool("lookup", {"path": "web"}, confirm=False)
        failed = await session.try_tool("fails", {}, confirm=False)
        tools = await session.tools()

        handshake = "initialize" if mode == "legacy" else "server/discover"
        sent = methods(session)
        assert sent[0] == ("client", handshake)
        for method in ("tools/list", "resources/read", "prompts/get", "tools/call"):
            assert ("client", method) in sent
        for entry in session.log.all():
            if entry.kind == "request" and entry.method != "subscriptions/listen":
                assert entry.status in ("ok", "error"), entry.method
                assert entry.response is not None and entry.ms is not None
        call = next(e for e in session.log.all() if e.method == "tools/call")
        assert call.request["params"]["name"] == "lookup"  # pyright: ignore

        everything = json.dumps(
            [e.detail().model_dump(mode="json") for e in session.log.all()]
        ) + json.dumps([t.model_dump(mode="json") for t in tools])
        for answer in (read, rendered, result, failed):
            everything += answer.model_dump_json()
        assert SECRET not in everything
        assert REDACTED in everything


@pytest.mark.parametrize("mode", MODES)
async def test_a_notification_sent_between_requests_arrives(mode: str) -> None:
    async with explorer(explorer_server(), mode) as session:
        await until(lambda: session.notification_stream)
        assert (await session.try_tool("announce", {}, confirm=False)).ok
        await until(lambda: ("server", "notifications/tools/list_changed") in methods(session))
        assert ("server", "notifications/progress") in methods(session)


@pytest.mark.parametrize("tool", ["ask_sampling", "ask_roots", "ask_elicit"])
async def test_a_handshake_server_that_asks_for_something_is_refused(tool: str) -> None:
    async with explorer(explorer_server(), "legacy") as session:
        result = await session.try_tool(tool, {}, confirm=False)
        assert not result.ok and result.code == "client_request_refused"
        asked = [e for e in session.log.all() if e.direction == "server" and e.kind == "request"]
        assert asked and asked[0].status == "error"
        assert asked[0].response["error"]["message"].endswith("not supported")  # pyright: ignore
        # The session goes on.
        assert await session.tools()


@pytest.mark.parametrize("tool", ["needs_input", "missing_capability"])
async def test_a_modern_server_that_needs_the_client_is_refused(tool: str) -> None:
    async with explorer(paged_server(), "auto") as session:
        names = [t.name for t in await session.tools()]
        assert names == ["first", "needs_input", "second", "missing_capability"]
        result = await session.try_tool(tool, {}, confirm=False)
        assert not result.ok and result.code == "client_request_refused"
        assert (await session.try_tool("first", {}, confirm=False)).text == "first"


@pytest.mark.parametrize(("mode", "method"), [("legacy", "ping"), ("auto", "server/discover")])
async def test_ping_times_what_the_generation_has(mode: str, method: str) -> None:
    async with explorer(explorer_server(), mode) as session:
        before = sum(1 for e in session.log.all() if e.method == method)
        result = await session.ping()
        assert result.ok and result.method == method and result.ms >= 0
        assert sum(1 for e in session.log.all() if e.method == method) == before + 1


async def test_closing_ends_the_session_on_the_server_for_good(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="mcp.server.streamable_http")
    async with mcp_server(explorer_server()) as url:
        session = ExplorerSession(
            endpoint(url), SecretStr(SECRET), loopback_policy(), mode="legacy"
        )
        await session.open()
        await session.aclose()
        assert "Terminating session" in caplog.text
        with pytest.raises(CallError):
            await session.tools()


async def test_a_server_that_cannot_be_reached_is_a_fixed_code() -> None:
    session = ExplorerSession(
        endpoint("http://127.0.0.1:1/mcp"), None, loopback_policy(), timeout_s=5
    )
    with pytest.raises(CallError) as refused:
        await session.open()
    assert refused.value.code == "connect_failed"
    await session.aclose()


@pytest.mark.parametrize("mode", MODES)
async def test_an_answer_over_1_mb_is_refused_and_the_session_says_so(mode: str) -> None:
    async with explorer(explorer_server(), mode) as session:
        await session.tools()
        lost: list[bool] = []
        session.on_lost = lambda: lost.append(True)
        result = await session.try_tool("huge", {}, confirm=False)
        assert not result.ok and result.code == "response_too_large"
        try:
            assert await session.tools()
        except CallError:
            assert lost, "a session that cannot go on must be reported as lost"


async def test_a_server_with_no_notification_stream_is_said_to_have_none() -> None:
    async with mcp_server(explorer_server(), stateless=True) as url:
        session = ExplorerSession(endpoint(url), None, loopback_policy(), mode="legacy")
        try:
            await session.open()
            assert not session.notification_stream
            assert await session.tools()
        finally:
            await session.aclose()


def request(n: int, size: int = 0) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"pad": "x" * size}}


def test_the_log_drops_the_oldest_and_counts_them() -> None:
    log = ExchangeLog(max_entries=3)
    for n in range(5):
        log.sent(request(n))
    assert [e.seq for e in log.all()] == [3, 4, 5]
    assert log.dropped == 2

    bytes_log = ExchangeLog(max_bytes=600_000)
    for n in range(4):
        bytes_log.sent(request(n, 200_000))
    assert len(bytes_log) == 2 and bytes_log.dropped == 2


def test_the_log_cuts_a_large_body_and_says_so() -> None:
    log = ExchangeLog()
    log.sent(request(1, 300_000))
    log.received({"jsonrpc": "2.0", "id": 1, "result": {"pad": "y" * 300_000}})
    detail = log.all()[0].detail()
    assert detail.request_cut and detail.response_cut
    assert isinstance(detail.request, str) and len(detail.request) == 256 * 1024
    assert detail.request_bytes > 300_000


def test_the_log_replays_from_a_revision_with_no_gap_or_duplicate() -> None:
    log = ExchangeLog()
    log.sent(request(1))
    log.sent(request(2))
    seen = log.since(0)
    last = seen[-1].rev
    log.received({"jsonrpc": "2.0", "id": 1, "result": {}})
    log.sent(request(3))
    again = log.since(last)
    assert [(e.seq, e.status) for e in again] == [(1, "ok"), (3, "pending")]


# The guard on a long-lived stream -----------------------------------------------------------


def long_lived(request: httpx2.Request) -> bool:
    return request.url.path == "/stream"


def events(count: int, size: int, delay: float = 0) -> Reply:
    part = b"data: " + b"x" * size + b"\n\n"
    return Reply(content_type="text/event-stream", parts=[(delay, part)] * count)


async def read_all(client: httpx2.AsyncClient, url: str) -> int:
    async with client.stream("GET", url) as response:
        return sum([len(chunk) async for chunk in response.aiter_bytes()])


async def test_a_long_lived_stream_outlives_the_idle_timeout_and_1_mb_in_total() -> None:
    async with stub_server(lambda _r: events(4, 400_000, delay=0.4)) as stub:
        client, transport = guarded_client(loopback_policy(), timeout_s=0.2, long_lived=long_lived)
        async with client:
            assert await read_all(client, f"{stub.url}/stream") > 1_500_000
        assert transport.error is None and transport.stream_error is None


async def test_the_same_stream_is_cut_for_a_call() -> None:
    """The worker's and the Test route's limits are what they were."""
    async with stub_server(lambda _r: events(4, 400_000)) as stub:
        client, transport = guarded_client(loopback_policy(), timeout_s=5)
        async with client:
            with pytest.raises(CallError) as refused:
                await read_all(client, f"{stub.url}/stream")
        assert refused.value.code == "response_too_large"
        assert transport.error is not None and transport.error.code == "response_too_large"

    async with stub_server(lambda _r: events(2, 10, delay=0.6)) as stub:
        client, transport = guarded_client(loopback_policy(), timeout_s=0.2)
        async with client:
            with pytest.raises(httpx2.ReadTimeout):
                await read_all(client, f"{stub.url}/stream")


async def test_an_event_over_the_cap_ends_the_stream_and_blames_nothing_else() -> None:
    def handler(received: Received) -> Reply:
        return events(1, RESPONSE_CAP + 10) if received.path == "/stream" else Reply()

    async with stub_server(handler) as stub:
        client, transport = guarded_client(loopback_policy(), timeout_s=5, long_lived=long_lived)
        async with client:
            with pytest.raises(CallError):
                await read_all(client, f"{stub.url}/stream")
            assert transport.stream_error is not None
            assert transport.stream_error.code == "response_too_large"
            assert transport.error is None
            assert (await client.get(f"{stub.url}/other")).status_code == 200


@pytest.mark.parametrize(
    ("reply", "policy", "code"),
    [
        (Reply(302, headers={"Location": "http://127.0.0.1/x"}), True, "redirect_refused"),
        (Reply(), False, "address_refused"),
    ],
)
async def test_a_long_lived_stream_is_guarded_like_any_request(
    reply: Reply, policy: bool, code: str
) -> None:
    async with stub_server(lambda _r: reply) as stub:
        client, transport = guarded_client(
            loopback_policy() if policy else GuardPolicy(), timeout_s=5, long_lived=long_lived
        )
        async with client:
            with pytest.raises(CallError):
                await read_all(client, f"{stub.url}/stream")
        assert transport.stream_error is not None and transport.stream_error.code == code
        assert transport.error is None


# Findings of the review ---------------------------------------------------------------------


async def test_a_long_lived_request_answered_with_no_event_stream_keeps_the_total_cap() -> None:
    body = (b"x" * 1000 + b"\n\n") * 1500  # blank lines must not reset the count

    async with stub_server(lambda _r: Reply(body=body, content_type="application/json")) as stub:
        opened: list[bool | None] = []
        client, transport = guarded_client(
            loopback_policy(), timeout_s=5, long_lived=long_lived, on_stream=opened.append
        )
        async with client:
            with pytest.raises(CallError) as refused:
                await read_all(client, f"{stub.url}/stream")
        assert refused.value.code == "response_too_large"
        assert transport.stream_error is not None and transport.error is None
        assert opened == [None]


async def test_a_refused_stream_is_not_counted_as_one_that_closed() -> None:
    async with stub_server(lambda _r: Reply(503)) as stub:
        opened: list[bool | None] = []
        client, _ = guarded_client(
            loopback_policy(), timeout_s=5, long_lived=long_lived, on_stream=opened.append
        )
        async with client:
            assert await read_all(client, f"{stub.url}/stream") >= 0
        assert opened == [None]


@pytest.mark.parametrize("mode", MODES)
async def test_the_sessions_own_stream_outlives_the_cap_in_total(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a small cap, the notification stream carries more than it in all."""
    monkeypatch.setattr("agentic_tools.custom.net.RESPONSE_CAP", 4_000)
    async with explorer(explorer_server(), mode) as session:
        await until(lambda: session.notification_stream)
        # A call reads the tool list again; once here, so the rounds add no more to the History.
        listed = await session.tools()

        async def cached() -> list[ExplorerTool]:
            return listed

        monkeypatch.setattr(session, "tools", cached)

        def changes() -> list[int]:
            return [
                e.request_bytes
                for e in session.log.all()
                if e.method == "notifications/tools/list_changed"
            ]

        # 60 rounds stay inside the History's 200 entries, so none is dropped from the count.
        for _ in range(60):
            assert (await session.try_tool("announce", {}, confirm=False)).ok
        await until(lambda: len(changes()) == 60, 15)
        # On the wire each is an SSE event of the message and its framing: past the cap in all.
        assert sum(changes()) + 60 * len("event: message\r\ndata: \r\n\r\n") > 4_000
        assert session.notification_stream and session.log.dropped == 0


def test_a_secret_in_a_method_name_is_redacted() -> None:
    log = ExchangeLog()
    with registered(SecretStr(SECRET)):
        log.received({"jsonrpc": "2.0", "method": f"notifications/{SECRET}"})
    assert SECRET not in log.all()[0].detail().model_dump_json()


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "objekt"},
        {"type": "object", "required": 5},
        {"properties": {"a": {"$ref": "#/nowhere"}, "owner": {"$ref": "#/nowhere"}}},
    ],
)
async def test_a_schema_that_cannot_be_checked_is_said_and_nothing_is_sent(
    schema: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    async with explorer(explorer_server(calls), "auto") as session:
        listed = session.tools

        async def odd() -> list[ExplorerTool]:
            found = await listed()
            tools = session._tools  # pyright: ignore[reportPrivateUsage]
            tools["post_note"].input_schema = schema
            tools["lookup"].output_schema = schema
            return found

        monkeypatch.setattr(session, "tools", odd)
        result = await session.try_tool("post_note", {"a": "t"}, confirm=True)
        assert result.code == "input_invalid" and calls == []

        ran = await session.try_tool("lookup", {"path": "web"}, confirm=False)
        assert ran.ok and calls == ["lookup"]
        assert not ran.output_checked or ran.output_valid is False


async def test_a_tool_that_stops_being_read_only_needs_confirmation_at_once() -> None:
    calls: list[str] = []
    server = explorer_server(calls)
    async with explorer(server, "auto") as session:
        assert (await session.try_tool("lookup", {"path": "web"}, confirm=False)).ok
        changed = server._tool_manager.get_tool("lookup")  # pyright: ignore[reportPrivateUsage]
        assert changed is not None
        changed.annotations = types.ToolAnnotations(read_only_hint=False)
        with pytest.raises(CallError) as refused:
            await session.try_tool("lookup", {"path": "web"}, confirm=False)
        assert refused.value.code == "write_not_confirmed"
        assert calls == ["lookup"]

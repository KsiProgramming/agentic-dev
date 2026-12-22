"""The explorer's event stream while the History changes under it (15.8). No database: the
generator is driven by hand, so that entries change while it waits at a frame."""

import asyncio
import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, cast

from fastapi.sse import ServerSentEvent

from agentic_api.custom_tools.explorer import ExplorerRegistry
from agentic_api.custom_tools.explorer_routes import stream_events
from agentic_tools.custom.exchanges import ExchangeLog


def message(n: int, method: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": n, "method": method}


async def test_an_entry_added_while_a_frame_is_being_sent_is_not_skipped() -> None:
    log = ExchangeLog()
    log.sent(message(1, "tools/list"))
    log.sent(message(2, "prompts/list"))
    entry: Any = SimpleNamespace(
        session=SimpleNamespace(log=log, notification_stream=True),
        streams=0,
        busy=0,
        closed=None,
        last_activity=0.0,
    )
    registry = ExplorerRegistry()
    request: Any = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(explorer=registry)))
    stream = cast(AsyncIterator[ServerSentEvent], stream_events(request, entry, None))
    sent: dict[int, str] = {}

    async def next_frame() -> None:
        frame = await asyncio.wait_for(anext(stream), 1)
        data = json.loads(frame.raw_data or "")
        if "seq" in data:
            sent[data["seq"]] = data["status"]

    await next_frame()  # stream
    await next_frame()  # seq 1; the generator now waits here
    log.sent(message(3, "resources/list"))
    log.received({"jsonrpc": "2.0", "id": 2, "result": {}})  # seq 2, already read, is answered
    for _ in range(3):
        await next_frame()

    assert sent == {1: "pending", 2: "ok", 3: "pending"}

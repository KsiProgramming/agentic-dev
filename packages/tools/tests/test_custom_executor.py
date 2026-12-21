"""The executor of a run's pinned user tools, over a stub HTTP endpoint on loopback."""

import json
import logging
from typing import Any

import pytest
from pydantic import JsonValue, SecretStr

from agentic_runtime.custom_tools import arguments_digest, idempotency_key
from agentic_runtime.plans import STALE_PREFIX, WritePlan
from agentic_tools.custom import CustomToolExecutor, probe_version
from agentic_tools.custom.testing import (
    Received,
    Reply,
    loopback_policy,
    make_version,
    pins,
    stub_server,
)

TOKEN = "sk-live-0123456789abcdef"


async def _secret(_connection: str) -> SecretStr:
    return SecretStr(TOKEN)


async def _no_secret(_connection: str) -> SecretStr | None:
    return None


def _executor(version: Any, **kw: Any) -> CustomToolExecutor:
    return CustomToolExecutor(
        pins(version), "run-1", kw.pop("secrets", _secret), loopback_policy(), **kw
    )


async def test_definitions_carry_the_description_the_schema_and_the_intent() -> None:
    version = make_version("http://127.0.0.1:1")
    [definition] = _executor(version).definitions()
    assert definition.name == "custom.owners"
    assert definition.description == "Looks up an owner."
    props = definition.input_schema["properties"]
    assert isinstance(props, dict)
    assert props["q"] == {"type": "string"}
    intent = props["description"]
    assert isinstance(intent, dict)
    assert intent["maxLength"] == 80
    assert definition.input_schema["required"] == ["q"]
    # the pinned schema itself is not changed
    assert "description" not in version.input_schema["properties"]  # type: ignore[operator]


async def test_a_schema_with_its_own_description_property_gets_no_intent() -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {"description": {"type": "string", "title": "mine"}},
        "required": ["description"],
    }
    version = make_version("http://127.0.0.1:1", input_schema=schema)
    [definition] = _executor(version).definitions()
    assert definition.input_schema["properties"] == {
        "description": {"type": "string", "title": "mine"}
    }
    async with stub_server() as stub:
        out = await _executor(make_version(stub.url, input_schema=schema)).call(
            "custom.owners", {"description": "real"}
        )
        assert not out.is_error
        assert stub.requests[0].json() == {"description": "real"}


async def test_a_read_call_posts_the_arguments_and_returns_json_as_data() -> None:
    async with stub_server(lambda r: Reply(body=b'{"owner": "team-a"}')) as stub:
        out = await _executor(make_version(stub.url)).call(
            "custom.owners", {"q": "svc", "description": "Find the owner"}, node_id="n1"
        )
        [request] = stub.requests
    assert not out.is_error
    assert out.data == {"owner": "team-a"}
    assert json.loads(out.text) == {"owner": "team-a"}
    assert request.method == "POST"
    assert request.path == "/lookup"
    assert request.json() == {"q": "svc"}  # the intent is dropped
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["agentic-run"] == "run-1"
    assert request.headers["agentic-node"] == "n1"
    assert request.headers["agentic-tool"] == "custom.owners@1"
    assert "idempotency-key" not in request.headers


async def test_a_header_credential_and_no_credential() -> None:
    async with stub_server() as stub:
        version = make_version(stub.url, auth="header", header_name="X-Api-Key")
        await _executor(version).call("custom.owners", {"q": "a"})
        assert stub.requests[0].headers["x-api-key"] == TOKEN
        assert "authorization" not in stub.requests[0].headers
        await _executor(make_version(stub.url, auth="none"), secrets=_no_secret).call(
            "custom.owners", {"q": "a"}
        )
        assert "authorization" not in stub.requests[1].headers


async def test_a_connection_that_needs_a_secret_and_has_none_is_not_usable() -> None:
    async with stub_server() as stub:
        out = await _executor(make_version(stub.url), secrets=_no_secret).call(
            "custom.owners", {"q": "a"}
        )
        assert stub.requests == []
    assert out.is_error
    assert out.text.startswith("connection_not_usable: ")


async def test_a_non_json_answer_is_text_only_and_a_non_object_is_wrapped() -> None:
    async with stub_server(lambda r: Reply(body=b"plain words", content_type="text/plain")) as stub:
        out = await _executor(make_version(stub.url)).call("custom.owners", {"q": "a"})
    assert (out.text, out.data, out.is_error) == ("plain words", None, False)
    async with stub_server(lambda r: Reply(body=b"[1, 2]")) as stub:
        out = await _executor(make_version(stub.url)).call("custom.owners", {"q": "a"})
    assert out.data == {"value": [1, 2]}


async def test_invalid_arguments_send_nothing() -> None:
    async with stub_server() as stub:
        executor = _executor(make_version(stub.url))
        for bad in ({}, {"q": 5}, {"q": "a", "extra": 1}):
            out = await executor.call("custom.owners", bad)  # type: ignore[arg-type]
            assert out.is_error
            assert out.text.startswith("input_invalid: ")
        assert stub.requests == []


async def test_output_schema_match_is_data_and_mismatch_is_output_invalid() -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {"owner": {"type": "string"}},
        "required": ["owner"],
    }
    async with stub_server(lambda r: Reply(body=b'{"owner": "a"}')) as stub:
        out = await _executor(make_version(stub.url, output_schema=schema)).call(
            "custom.owners", {"q": "a"}
        )
    assert out.data == {"owner": "a"}
    async with stub_server(lambda r: Reply(body=b'{"owner": 3}')) as stub:
        out = await _executor(make_version(stub.url, output_schema=schema)).call(
            "custom.owners", {"q": "a"}
        )
    assert out.is_error
    assert out.text.startswith("output_invalid: ")
    assert out.data is None
    async with stub_server(lambda r: Reply(body=b"nope", content_type="text/plain")) as stub:
        out = await _executor(make_version(stub.url, output_schema=schema)).call(
            "custom.owners", {"q": "a"}
        )
    assert out.text.startswith("output_invalid: ")


async def test_4xx_keeps_2000_redacted_chars_and_5xx_the_code_only() -> None:
    body = (b"e" * 1990) + TOKEN.encode() + (b"f" * 3000)
    async with stub_server(lambda r: Reply(404, body, content_type="text/plain")) as stub:
        out = await _executor(make_version(stub.url)).call("custom.owners", {"q": "a"})
    assert out.is_error
    head, _, excerpt = out.text.partition("\n")
    assert head.startswith("http_404: ")
    assert 0 < len(excerpt) <= 2000
    assert TOKEN not in out.text
    assert excerpt.startswith("e" * 1990)
    async with stub_server(lambda r: Reply(500, b"internal secret detail")) as stub:
        out = await _executor(make_version(stub.url)).call("custom.owners", {"q": "a"})
    assert out.is_error
    assert out.text.startswith("http_500: ")
    assert "internal secret detail" not in out.text


async def test_an_endpoint_that_echoes_its_token_cannot_leak_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def echo(r: Received) -> Reply:
        token = r.headers["authorization"]
        if r.json()["q"] == "bad":
            return Reply(400, f"bad request for {token}".encode(), content_type="text/plain")
        return Reply(body=json.dumps({"seen": token, "nested": [{"t": TOKEN}], TOKEN: 1}).encode())

    caplog.set_level(logging.DEBUG)
    async with stub_server(echo) as stub:
        executor = _executor(make_version(stub.url, writes=True))
        ok = await executor.call("custom.owners", {"q": "good"}, node_id="n")
        bad = await executor.call("custom.owners", {"q": "bad"}, node_id="n")
        read = await _executor(make_version(stub.url)).call("custom.owners", {"q": "good"})
    for out in (ok, bad, read):
        assert TOKEN not in out.text
        assert TOKEN not in json.dumps(out.data)
    assert "[REDACTED]" in ok.text
    assert bad.is_error
    assert TOKEN not in caplog.text


async def test_a_write_carries_idempotency_headers_and_reports_what_was_sent() -> None:
    async with stub_server(lambda r: Reply(201, b'{"id": 7}')) as stub:
        version = make_version(stub.url, writes=True)
        executor = _executor(version)
        args: dict[str, JsonValue] = {"q": "a"}
        first = await executor.call("custom.owners", dict(args), node_id="n1")
        again = await executor.call("custom.owners", dict(args), node_id="n1")
        other = await executor.call("custom.owners", dict(args), node_id="n2")
    keys = [r.headers["idempotency-key"] for r in stub.requests]
    assert keys[0] == keys[1] == idempotency_key("run-1", "n1", args)
    assert keys[2] != keys[0]
    assert stub.requests[0].headers["agentic-node"] == "n1"
    assert first.data == {
        "tool": "custom.owners",
        "version": 1,
        "url": f"{stub.url}/lookup",
        "method": "POST",
        "arguments_sha256": arguments_digest(args),
        "status": 201,
        "response": {"id": 7},
    }
    assert again.data == first.data
    assert other.data is not None


async def test_plan_mode_sends_nothing_and_returns_a_call_tool_plan() -> None:
    async with stub_server() as stub:
        version = make_version(stub.url, writes=True)
        out = await _executor(version).call(
            "custom.owners", {"q": f"hello {TOKEN}", "plan": True}, node_id="n1"
        )
        assert stub.requests == []
    assert not out.is_error
    assert out.data is not None
    plan = WritePlan.model_validate(out.data)
    assert plan.action == "call_tool"
    assert plan.tool == "custom.owners"
    assert plan.summary == f"Call `custom.owners` v1: POST {stub.url}/lookup"
    assert plan.target.kind == "tool"
    assert plan.target.label == "127.0.0.1"
    assert plan.fields == {
        "tool": "custom.owners",
        "version": 1,
        "url": f"{stub.url}/lookup",
        "method": "POST",
        "arguments_sha256": arguments_digest({"q": f"hello {TOKEN}"}),
    }
    assert plan.expect == {"version": 1, "url": f"{stub.url}/lookup"}
    assert plan.body is not None
    assert plan.body.startswith("```json\n") and plan.body.endswith("\n```")
    assert '"q"' in plan.body


async def test_plan_mode_with_invalid_arguments_is_an_error() -> None:
    async with stub_server() as stub:
        out = await _executor(make_version(stub.url, writes=True)).call(
            "custom.owners", {"plan": True}
        )
    assert out.is_error
    assert out.text.startswith("input_invalid: ")


async def test_a_plan_plans_the_url_the_call_then_sends_to_and_expect_must_match() -> None:
    async with stub_server() as stub:
        version = make_version(stub.url, writes=True)
        executor = _executor(version)
        plan = WritePlan.model_validate(
            (await executor.call("custom.owners", {"q": "a", "plan": True})).data
        )
        ok = await executor.call("custom.owners", {"q": "a", "expect": plan.expect})
        assert not ok.is_error
        assert len(stub.requests) == 1
        wrongs: list[JsonValue] = [
            {"version": 2, "url": plan.expect["url"]},
            {"version": 1, "url": "https://elsewhere.test/lookup"},
        ]
        for wrong in wrongs:
            stale = await executor.call("custom.owners", {"q": "a", "expect": wrong})
            assert stale.is_error
            assert stale.text.startswith(f"{STALE_PREFIX}: ")
        assert len(stub.requests) == 1  # a stale call sends nothing


async def test_on_request_reports_every_call_without_content() -> None:
    seen: list[tuple[str | None, str, dict[str, JsonValue], dict[str, JsonValue]]] = []

    async def hook(
        node: str | None, name: str, args: dict[str, JsonValue], info: dict[str, JsonValue]
    ) -> None:
        seen.append((node, name, args, info))

    async with stub_server(
        lambda r: Reply(400 if r.json()["q"] == "bad" else 200, b'{"a": 1}')
    ) as stub:
        executor = _executor(make_version(stub.url), on_request=hook)
        await executor.call("custom.owners", {"q": "good"}, node_id="n1")
        await executor.call("custom.owners", {"q": "bad"}, node_id="n1")
        await executor.call("custom.owners", {"q": 1}, node_id="n1")  # invalid: nothing sent
    assert len(seen) == 2
    node, name, _args, info = seen[0]
    assert (node, name) == ("n1", "custom.owners")
    assert set(info) == {
        "tool", "version", "connection", "kind", "method", "host", "path",
        "status", "ms", "bytes_out", "bytes_in",
    }  # fmt: skip
    assert info["tool"] == "custom.owners"
    assert info["version"] == 1
    assert info["connection"] == "team-api"
    assert info["kind"] == "http"
    assert info["method"] == "POST"
    assert info["host"] == "127.0.0.1"
    assert info["path"] == "/lookup"
    assert info["status"] == 200
    assert info["bytes_out"] == len(b'{"q":"good"}') + 1  # `{"q": "good"}` with a space
    assert info["bytes_in"] == len(b'{"a": 1}')
    assert isinstance(info["ms"], int)
    assert seen[1][3]["status"] == 400  # a failure is reported too


async def test_probe_version_makes_one_real_call_and_checks_the_schemas() -> None:
    schema: dict[str, JsonValue] = {
        "type": "object",
        "properties": {"owner": {"type": "string"}},
        "required": ["owner"],
    }
    async with stub_server(
        lambda r: Reply(body=json.dumps({"owner": 1, "t": r.headers["authorization"]}).encode())
    ) as stub:
        version = make_version(stub.url, output_schema=schema)
        result = await probe_version(
            version, SecretStr(TOKEN), {"q": "a"}, loopback_policy(), "test-run"
        )
        invalid = await probe_version(version, SecretStr(TOKEN), {}, loopback_policy(), "t")
        assert len(stub.requests) == 1
    assert result.status == 200
    assert result.output_checked and result.output_valid is False
    assert result.code == "output_invalid"
    assert result.ms >= 0
    assert TOKEN not in result.model_dump_json()
    assert not invalid.input_valid
    assert invalid.code == "input_invalid"


async def test_a_test_call_has_no_node_header() -> None:
    async with stub_server(lambda r: Reply(body=b'{"owner": "team-a"}')) as stub:
        version = make_version(stub.url)
        result = await probe_version(
            version, SecretStr(TOKEN), {"q": "svc"}, loopback_policy(), "test-owners"
        )
        [request] = stub.requests
    assert result.ok
    assert "agentic-node" not in request.headers
    assert request.headers["agentic-tool"] == "custom.owners@1"

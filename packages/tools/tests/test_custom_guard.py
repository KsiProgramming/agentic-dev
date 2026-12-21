"""The guard of a user tool call: which addresses may be reached, and how."""

import asyncio
import ipaddress
from collections.abc import Sequence

import pytest
from pydantic import JsonValue, SecretStr

from agentic_runtime.custom_tools import PinnedCustomTools
from agentic_tools.custom import (
    CallError,
    CustomToolExecutor,
    GuardPolicy,
    allowed_networks_from_env,
    parse_allowed_networks,
)
from agentic_tools.custom.net import ALLOWED_NETWORKS_ENV, guarded_client
from agentic_tools.custom.testing import Reply, loopback_policy, make_version, pins, stub_server

TOKEN = SecretStr("tok-0123456789")


async def _secret(_connection: str) -> SecretStr:
    return TOKEN


def _resolver(*addresses: str):
    async def resolve(host: str, port: int) -> Sequence[str]:
        return list(addresses)

    return resolve


def _executor(version_url: str, policy: GuardPolicy) -> CustomToolExecutor:
    return CustomToolExecutor(
        pins(make_version(version_url)), "run-1", _secret, policy, on_request=None
    )


REFUSED = [
    "127.0.0.1",
    "10.0.0.5",
    "172.16.4.4",
    "192.168.1.1",
    "169.254.1.1",
    "100.64.0.1",
    "100.127.255.254",
    "0.0.0.0",
    "224.0.0.1",
    "240.0.0.1",
    "::1",
    "fe80::1",
    "fd00::1",
    "::",
    "ff02::1",
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "::ffff:169.254.169.254",
]


@pytest.mark.parametrize("address", REFUSED)
async def test_address_classes_are_refused(address: str) -> None:
    executor = _executor("https://svc.test", GuardPolicy((), _resolver(address)))
    out = await executor.call("custom.owners", {"q": "x"})
    assert out.is_error
    assert out.text.startswith("address_refused: ")


async def test_a_mixed_public_and_private_answer_is_refused() -> None:
    for answer in (["93.184.216.34", "10.0.0.1"], ["10.0.0.1", "93.184.216.34"]):
        executor = _executor("https://svc.test", GuardPolicy((), _resolver(*answer)))
        out = await executor.call("custom.owners", {"q": "x"})
        assert out.text.startswith("address_refused: ")


async def test_a_public_address_is_resolved_and_private_is_false() -> None:
    resolved = await GuardPolicy((), _resolver("93.184.216.34")).resolve("svc.test", 443)
    assert resolved.ip == "93.184.216.34"
    assert not resolved.private


async def test_a_private_network_can_be_allowed() -> None:
    policy = GuardPolicy(
        parse_allowed_networks("10.0.0.0/8, 192.168.0.0/16"), _resolver("10.1.2.3")
    )
    resolved = await policy.resolve("svc.test", 443)
    assert resolved.ip == "10.1.2.3"
    assert resolved.private
    with pytest.raises(CallError) as refused:
        await GuardPolicy(parse_allowed_networks("10.0.0.0/8"), _resolver("172.16.0.1")).resolve(
            "svc.test", 443
        )
    assert refused.value.code == "address_refused"


@pytest.mark.parametrize(
    "address",
    [
        "169.254.169.254",
        "169.254.170.2",
        "fd00:ec2::254",
        "100.100.100.200",
        "192.0.0.192",
        "169.254.0.7",
        "::ffff:169.254.169.254",
    ],
)
async def test_metadata_addresses_are_refused_even_when_allowed(address: str) -> None:
    everything = parse_allowed_networks(
        "0.0.0.0/0 ::/0 169.254.0.0/16 100.100.100.200/32 192.0.0.192/32 fd00:ec2::254/128"
    )
    executor = _executor("https://svc.test", GuardPolicy(everything, _resolver(address)))
    out = await executor.call("custom.owners", {"q": "x"})
    assert out.text.startswith("address_refused: ")


async def test_plain_http_is_refused_outside_the_allowed_networks() -> None:
    executor = _executor("http://svc.test", GuardPolicy((), _resolver("93.184.216.34")))
    out = await executor.call("custom.owners", {"q": "x"})
    assert out.text.startswith("address_refused: ")
    # inside the allowed networks it is allowed (the stub is on loopback)
    async with stub_server() as stub:
        out = await _executor(stub.url, loopback_policy()).call("custom.owners", {"q": "x"})
        assert not out.is_error, out.text
        assert len(stub.requests) == 1


async def test_plain_http_to_a_host_with_one_address_outside_is_refused() -> None:
    policy = GuardPolicy(
        parse_allowed_networks("127.0.0.0/8"), _resolver("127.0.0.1", "93.184.216.34")
    )
    out = await _executor("http://svc.test", policy).call("custom.owners", {"q": "x"})
    assert out.text.startswith("address_refused: ")


async def test_the_connection_goes_to_the_pinned_address_with_the_hostname_kept() -> None:
    async with stub_server() as stub:
        answers = [["127.0.0.1"], ["10.255.255.1"], ["10.255.255.2"]]
        calls: list[str] = []

        async def resolve(host: str, port: int) -> Sequence[str]:
            calls.append(host)
            return answers[len(calls) - 1]

        client, _ = guarded_client(
            GuardPolicy(parse_allowed_networks("127.0.0.0/8"), resolve), timeout_s=5
        )
        async with client:
            first = await client.post(f"http://svc.test:{stub.port}/a", content=b"{}")
            second = await client.post(f"http://svc.test:{stub.port}/b", content=b"{}")
        assert first.status_code == second.status_code == 200
        assert calls == ["svc.test"]  # resolved once; the second answer was never asked for
        assert [r.path for r in stub.requests] == ["/a", "/b"]
        assert stub.requests[0].headers["host"] == f"svc.test:{stub.port}"


async def test_an_address_literal_is_checked_too() -> None:
    out = await _executor("https://10.0.0.9", GuardPolicy((), _resolver())).call(
        "custom.owners", {"q": "x"}
    )
    assert out.text.startswith("address_refused: ")


async def test_a_redirect_is_never_followed() -> None:
    async with stub_server() as target:
        async with stub_server(
            lambda r: Reply(302, b"", {"Location": f"{target.url}/elsewhere"})
        ) as redirecting:
            out = await _executor(redirecting.url, loopback_policy()).call(
                "custom.owners", {"q": "x"}
            )
        assert out.is_error
        assert out.text.startswith("redirect_refused: ")
        assert target.requests == []


async def test_a_tls_handshake_failure_is_tls_error() -> None:
    async def garbage(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 400 not tls\r\n\r\n")  # a server that does not speak TLS
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(garbage, "127.0.0.1", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        out = await _executor(f"https://127.0.0.1:{port}", loopback_policy()).call(
            "custom.owners", {"q": "x"}
        )
    finally:
        server.close()
        await server.wait_closed()
    assert out.is_error
    assert out.text.startswith("tls_error: "), out.text


async def test_the_total_time_is_the_tools_timeout() -> None:
    async with stub_server(lambda r: Reply(delay=3)) as stub:
        version = make_version(stub.url, timeout_s=1)
        executor = CustomToolExecutor(pins(version), "run-1", _secret, loopback_policy())
        out = await executor.call("custom.owners", {"q": "x"})
    assert out.text.startswith("timeout: ")


async def test_a_response_over_1_mb_is_cut() -> None:
    big = b'{"v":"' + b"a" * (1024 * 1024 + 10) + b'"}'
    for reply in (Reply(body=big), Reply(body=big, chunked_unbounded=True)):
        async with stub_server(lambda r, reply=reply: reply) as stub:
            out = await _executor(stub.url, loopback_policy()).call("custom.owners", {"q": "x"})
        assert out.text.startswith("response_too_large: "), out.text[:80]


async def test_a_request_over_256_kb_is_not_sent() -> None:
    schema: dict[str, JsonValue] = {"type": "object", "properties": {"q": {"type": "string"}}}
    async with stub_server() as stub:
        version = make_version(stub.url, input_schema=schema)
        executor = CustomToolExecutor(pins(version), "run-1", _secret, loopback_policy())
        out = await executor.call("custom.owners", {"q": "x" * (256 * 1024 + 1)})
        assert out.text.startswith("request_too_large: ")
        assert stub.requests == []


def test_allowed_networks_are_parsed_from_a_list_and_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert parse_allowed_networks("10.0.0.0/8, 192.168.0.0/16  fd00::/8") == (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("192.168.0.0/16"),
        ipaddress.ip_network("fd00::/8"),
    )
    assert parse_allowed_networks("") == ()
    with pytest.raises(ValueError, match="not-a-network"):
        parse_allowed_networks("not-a-network")
    monkeypatch.setenv(ALLOWED_NETWORKS_ENV, "10.0.0.0/8")
    assert allowed_networks_from_env() == (ipaddress.ip_network("10.0.0.0/8"),)
    monkeypatch.delenv(ALLOWED_NETWORKS_ENV)
    assert allowed_networks_from_env() == ()


async def test_an_unpinned_tool_is_unknown() -> None:
    executor = CustomToolExecutor(PinnedCustomTools(), "run-1", _secret, loopback_policy())
    out = await executor.call("custom.nope", {})
    assert out.is_error
    assert out.text.startswith("unknown_tool: ")

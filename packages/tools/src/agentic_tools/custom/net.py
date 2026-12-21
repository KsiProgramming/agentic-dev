"""The guarded network client of a user tool call (15.4).

One `httpx2.AsyncClient` serves the worker's executor and the API's test. It is built on a
transport that, for every host:

- requires HTTPS, and plain `http` only for hosts whose addresses are all inside the allowed
  networks (`USER_TOOLS_ALLOWED_NETWORKS`);
- resolves DNS once and connects to the address it checked (the TLS server name and the `Host`
  header keep the hostname), so a second DNS answer is never used;
- refuses loopback, link-local, private, CGNAT, unspecified, multicast and reserved addresses
  (and IPv4-mapped IPv6 forms of them) unless an allowed network covers them, and the cloud
  metadata addresses always; a host with any refused address is refused;
- never follows a redirect, sends at most 256 KB and reads at most 1 MB.
"""

import asyncio
import ipaddress
import os
import socket
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from typing import Any, Final, NamedTuple, cast

import httpcore2
import httpx2
from httpcore2._backends.anyio import AnyIOBackend  # pyright: ignore[reportPrivateImportUsage]

from agentic_runtime.custom_tools import (
    ADDRESS_REFUSED,
    CONNECT_FAILED,
    CONNECT_TIMEOUT_S,
    REDIRECT_REFUSED,
    REQUEST_CAP,
    REQUEST_TOO_LARGE,
    RESPONSE_CAP,
    RESPONSE_TOO_LARGE,
    TIMEOUT,
    TLS_ERROR,
)

from .errors import CallError

ALLOWED_NETWORKS_ENV: Final = "USER_TOOLS_ALLOWED_NETWORKS"

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
type Resolver = Callable[[str, int], Awaitable[Sequence[str]]]

ALWAYS_REFUSED: Final[tuple[IPNetwork, ...]] = tuple(
    ipaddress.ip_network(n)
    for n in (
        "169.254.0.0/16",  # link-local, AWS and Azure metadata, ECS task credentials
        "fd00:ec2::254/128",  # AWS metadata over IPv6
        "100.100.100.200/32",  # Alibaba Cloud metadata
        "192.0.0.192/32",  # Oracle Cloud metadata
    )
)
"""The cloud metadata addresses: refused even when an allowed network covers them."""


def parse_allowed_networks(value: str | None) -> tuple[IPNetwork, ...]:
    """The CIDRs of a comma or space separated list (`10.0.0.0/8, 127.0.0.1/32`). A bare address
    is a single-host network. Raises `ValueError` for a part that is not a network."""
    if not value:
        return ()
    parts = value.replace(",", " ").split()
    return tuple(ipaddress.ip_network(p, strict=False) for p in parts)


def allowed_networks_from_env() -> tuple[IPNetwork, ...]:
    """The deployment's `USER_TOOLS_ALLOWED_NETWORKS`; none when it is unset."""
    return parse_allowed_networks(os.environ.get(ALLOWED_NETWORKS_ENV))


async def system_resolver(host: str, port: int) -> Sequence[str]:
    """Every address `host` resolves to, in the system's order."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found: list[str] = []
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        if address not in found:
            found.append(address)
    return found


def _unmapped(ip: IPAddress) -> IPAddress:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _in(ip: IPAddress, networks: Iterable[IPNetwork]) -> bool:
    return any(ip.version == n.version and ip in n for n in networks)


class Resolved(NamedTuple):
    ip: str
    private: bool
    """Every address of the host is inside the allowed networks."""


class GuardPolicy:
    """Which addresses a call may reach."""

    def __init__(
        self,
        allowed_networks: Iterable[IPNetwork] = (),
        resolver: Resolver | None = None,
    ) -> None:
        self.allowed_networks: tuple[IPNetwork, ...] = tuple(allowed_networks)
        self.resolver: Resolver = resolver or system_resolver

    @classmethod
    def from_env(cls, resolver: Resolver | None = None) -> "GuardPolicy":
        return cls(allowed_networks_from_env(), resolver)

    def is_metadata(self, ip: IPAddress) -> bool:
        return _in(_unmapped(ip), ALWAYS_REFUSED)

    def is_allowed_network(self, ip: IPAddress) -> bool:
        return _in(_unmapped(ip), self.allowed_networks)

    def refuses(self, ip: IPAddress) -> bool:
        """Whether a call may not connect to `ip`."""
        plain = _unmapped(ip)
        if self.is_metadata(plain):
            return True
        if self.is_allowed_network(plain):
            return False
        return plain.is_multicast or plain.is_reserved or not plain.is_global

    async def resolve(self, host: str, port: int) -> "Resolved":
        """The one address to connect to for `host`. Every address `host` resolves to must be
        allowed; `Resolved.private` says whether they are all inside the allowed networks (which
        plain `http` needs)."""
        try:
            literal = ipaddress.ip_address(host.strip("[]"))
            raw: Sequence[str] = [str(literal)]
        except ValueError:
            try:
                raw = await self.resolver(host, port)
            except OSError as e:
                raise CallError(CONNECT_FAILED) from e
        addresses = [ipaddress.ip_address(a) for a in raw]
        if not addresses:
            raise CallError(CONNECT_FAILED)
        if any(self.refuses(a) for a in addresses):
            raise CallError(ADDRESS_REFUSED)
        # One address is pinned: prefer IPv4, which containers reach more often than IPv6.
        chosen = next((a for a in addresses if a.version == 4), addresses[0])
        return Resolved(str(chosen), all(self.is_allowed_network(a) for a in addresses))


class _PinnedBackend(httpcore2.AsyncNetworkBackend):
    """Connects to the address the guard checked, whatever name the pool asks for."""

    def __init__(self, pins: dict[str, str]) -> None:
        self._pins = pins
        self._inner = AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        ip = self._pins.get(host)
        if ip is None:  # never connect to a name the guard has not resolved
            raise CallError(ADDRESS_REFUSED)
        return await self._inner.connect_tcp(
            ip, port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        raise CallError(ADDRESS_REFUSED)

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _CappedStream(httpx2.AsyncByteStream):
    """A response body that fails once it passes the read cap."""

    def __init__(self, inner: httpx2.AsyncByteStream, guard: "GuardedTransport") -> None:
        self._inner = inner
        self._guard = guard
        self._seen = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for part in self._inner:
            self._seen += len(part)
            if self._seen > RESPONSE_CAP:
                raise self._guard.fail(CallError(RESPONSE_TOO_LARGE))
            yield part

    async def aclose(self) -> None:
        await self._inner.aclose()


class GuardedTransport(httpx2.AsyncHTTPTransport):
    """An `httpx2` transport that applies the guard to every request. When it refuses a request
    the error is also kept in `error`, for callers (the MCP SDK) that wrap what the client
    raises."""

    def __init__(self, policy: GuardPolicy) -> None:
        super().__init__(verify=True, trust_env=False, http2=False)
        self._policy = policy
        self._pins: dict[str, str] = {}
        self._resolved: dict[str, Resolved] = {}
        self.error: CallError | None = None
        self._pool = httpcore2.AsyncConnectionPool(  # pyright: ignore[reportIncompatibleUnannotatedOverride]
            ssl_context=httpx2.create_ssl_context(verify=True, trust_env=False),
            http1=True,
            http2=False,
            network_backend=_PinnedBackend(self._pins),
        )

    def fail(self, error: CallError) -> CallError:
        if self.error is None:
            self.error = error
        return error

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        if url.scheme not in ("http", "https"):
            raise self.fail(CallError(ADDRESS_REFUSED))
        length = request.headers.get("content-length")
        if length is not None and length.isdigit() and int(length) > REQUEST_CAP:
            raise self.fail(CallError(REQUEST_TOO_LARGE))
        host = url.host
        if host not in self._resolved:
            try:
                self._resolved[host] = await self._policy.resolve(
                    host, url.port or (443 if url.scheme == "https" else 80)
                )
            except CallError as e:
                raise self.fail(e) from e
            self._pins[host] = self._resolved[host].ip
        if url.scheme == "http" and not self._resolved[host].private:
            raise self.fail(CallError(ADDRESS_REFUSED))
        try:
            response = await super().handle_async_request(request)
        except CallError as e:
            raise self.fail(e) from e
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise self.fail(CallError(REDIRECT_REFUSED))
        stream = cast(httpx2.AsyncByteStream, response.stream)
        return httpx2.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_CappedStream(stream, self),
            extensions=response.extensions,
        )


def guarded_client(
    policy: GuardPolicy,
    *,
    timeout_s: float,
    headers: dict[str, str] | None = None,
) -> tuple[httpx2.AsyncClient, GuardedTransport]:
    """A client whose every request goes through the guard, and its transport. `timeout_s` is
    each network operation's limit; callers also bound the whole call."""
    transport = GuardedTransport(policy)
    client = httpx2.AsyncClient(
        transport=transport,
        headers=headers,
        follow_redirects=False,
        trust_env=False,
        timeout=httpx2.Timeout(timeout_s, connect=CONNECT_TIMEOUT_S),
    )
    return client, transport


def classify(error: BaseException, transport: GuardedTransport | None = None) -> CallError:
    """The fixed error for an exception raised during a call."""
    if transport is not None and transport.error is not None:
        return transport.error
    seen: BaseException | None = error
    depth = 0
    while seen is not None and depth < 8:
        if isinstance(seen, CallError):
            return seen
        if isinstance(seen, ssl.SSLError):
            return CallError(TLS_ERROR)
        if isinstance(seen, (httpx2.TimeoutException, TimeoutError)):
            return CallError(TIMEOUT)
        if isinstance(seen, httpx2.ConnectError):
            text = str(seen).lower()
            if "ssl" in text or "certificate" in text or "tls" in text:
                return CallError(TLS_ERROR)
        seen = seen.__cause__ or seen.__context__
        depth += 1
    return CallError(CONNECT_FAILED)

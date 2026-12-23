"""User-authored tools (15.4): a team's own HTTP or remote MCP endpoint, called by its agents.

The pure model, the caps and the fixed error codes are here, below the engine, the store, the API
and the tools that all use them. A tool is `custom.<tool_id>`. It is published in versions that
never change; each version names a *connection* (the endpoint a team hosts, with its credential)
and holds what a call needs: the path or the remote tool, the schemas, the declared legs of the
lethal trifecta and whether it writes. The credential is never part of a version: the worker and
the API's test route read it from the connection when they call.

`PinnedCustomTools` is what one run holds: the versions its workflow pinned, as they were when the
run was created, with the endpoint they were published against. A newer version published later
never changes a run in flight.
"""

import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

CUSTOM_PREFIX: Final = "custom."
TOOL_ID_PATTERN: Final = r"^[a-z][a-z0-9_]{0,47}$"
"""A tool's id: lowercase letters, digits and underscores, at most 48, starting with a letter."""
CONNECTION_ID_PATTERN: Final = r"^[a-z][a-z0-9-]{0,47}$"
"""A connection's id (a slug): lowercase letters, digits and hyphens, at most 48."""
PATH_PATTERN: Final = r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/-]*$"
"""An HTTP tool's path: it starts with `/` and holds no placeholder, query or fragment."""
REMOTE_TOOL_PATTERN: Final = r"^[A-Za-z0-9_.:\-]{1,128}$"
DESCRIPTION_CAP: Final = 1_024
"""The most characters of a version's description."""
NAME_CAP: Final = 80
TIMEOUT_DEFAULT_S: Final = 10
TIMEOUT_MAX_S: Final = 60
CONNECT_TIMEOUT_S: Final = 5
REQUEST_CAP: Final = 256 * 1024
"""The most bytes a call sends."""
RESPONSE_CAP: Final = 1024 * 1024
"""The most bytes a call reads."""
ERROR_BODY_CAP: Final = 2_000
"""The most characters of a 4xx body kept in an error, after redaction."""
MAX_PINS: Final = 16
"""The most tools one workflow pins."""
MAX_VERSION: Final = 2_147_483_647

# The fixed error codes of a call. `http_<status>` is built by `http_error_code`.
INPUT_INVALID: Final = "input_invalid"
OUTPUT_INVALID: Final = "output_invalid"
TIMEOUT: Final = "timeout"
REDIRECT_REFUSED: Final = "redirect_refused"
ADDRESS_REFUSED: Final = "address_refused"
TLS_ERROR: Final = "tls_error"
RESPONSE_TOO_LARGE: Final = "response_too_large"
TOOL_CHANGED: Final = "tool_changed"
CONNECTION_NOT_USABLE: Final = "connection_not_usable"
REQUEST_TOO_LARGE: Final = "request_too_large"
CONNECT_FAILED: Final = "connect_failed"
UNKNOWN_TOOL: Final = "unknown_tool"
REMOTE_TOOL_NOT_LISTED: Final = "remote_tool_not_listed"
CLIENT_REQUEST_REFUSED: Final = "client_request_refused"
"""An MCP server asked the client for something (sampling, roots, elicitation) during an explorer
action; the platform answers none of them (15.8)."""
ERROR_CODES: Final = frozenset(
    {
        INPUT_INVALID,
        OUTPUT_INVALID,
        TIMEOUT,
        REDIRECT_REFUSED,
        ADDRESS_REFUSED,
        TLS_ERROR,
        RESPONSE_TOO_LARGE,
        TOOL_CHANGED,
        CONNECTION_NOT_USABLE,
        REQUEST_TOO_LARGE,
        CONNECT_FAILED,
        UNKNOWN_TOOL,
        REMOTE_TOOL_NOT_LISTED,
        CLIENT_REQUEST_REFUSED,
    }
)

# Headers of every call (HTTP) and the engine-only arguments the executor understands.
HEADER_RUN: Final = "Agentic-Run"
HEADER_NODE: Final = "Agentic-Node"
HEADER_TOOL: Final = "Agentic-Tool"
HEADER_IDEMPOTENCY: Final = "Idempotency-Key"

type ConnectionKind = Literal["http", "mcp"]
type AuthKind = Literal["none", "bearer", "header"]

ToolId = Annotated[str, Field(pattern=TOOL_ID_PATTERN)]
ConnectionId = Annotated[str, Field(pattern=CONNECTION_ID_PATTERN)]


def valid_path(path: str) -> bool:
    """Whether `path` can be an HTTP tool's path: the characters of `PATH_PATTERN`, no `//` and no
    `..` segment. The store and the drafts (15.5) apply this one rule."""
    return (
        re.fullmatch(PATH_PATTERN, path) is not None
        and "//" not in path
        and ".." not in path.split("/")
    )


def tool_name(tool_id: str) -> str:
    """`custom.<tool_id>`, the name nodes use."""
    return f"{CUSTOM_PREFIX}{tool_id}"


def is_custom(name: str) -> bool:
    return name.startswith(CUSTOM_PREFIX)


def tool_id_of(name: str) -> str | None:
    """The id of the user tool `name` (`custom.x` gives `x`), or `None` for any other name or an
    id that is not valid."""
    if not name.startswith(CUSTOM_PREFIX):
        return None
    tool_id = name.removeprefix(CUSTOM_PREFIX)
    return tool_id if re.fullmatch(TOOL_ID_PATTERN, tool_id) else None


def http_error_code(status: int) -> str:
    return f"http_{status}"


def writes_need_sends_out(writes: bool, sends_out: bool) -> str | None:
    """Why the legs of a version are not allowed, or `None`: a tool that writes sends out."""
    if writes and not sends_out:
        return "a tool that writes sends data out: set `sends_out` to true"
    return None


def arguments_digest(arguments: Mapping[str, JsonValue]) -> str:
    """The sha256 of a call's arguments as canonical JSON: what a write's plan and its result
    are compared by, and what the idempotency key is made from."""
    text = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def schema_digest(schema: Mapping[str, JsonValue]) -> str:
    """The sha256 of a JSON Schema as canonical JSON (an MCP tool's `tool_changed` check)."""
    text = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def idempotency_key(run_id: str, node_id: str, arguments: Mapping[str, JsonValue]) -> str:
    """The `Idempotency-Key` of a write: the same for a step run again after a crash (same run,
    node and arguments), so the endpoint can deduplicate it."""
    seed = f"{run_id}:{node_id}:{arguments_digest(arguments)}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:48]


class CustomToolRef(BaseModel):
    """One tool a workflow pins: its id and the version. There is no "latest"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ToolId = Field(description="The tool's id; nodes name it `custom.<id>`.")
    version: int = Field(ge=1, le=MAX_VERSION, description="The version the workflow is pinned to.")


class ToolEndpoint(BaseModel):
    """The endpoint a connection names, as a version is published against it. `base_url` never
    changes after the connection is created."""

    model_config = ConfigDict(frozen=True)

    connection_id: str
    kind: ConnectionKind
    base_url: str
    auth: AuthKind = "none"
    header_name: str | None = None


class CustomToolVersionData(BaseModel):
    """One version of a user tool as the platform stores it: it never changes. `endpoint` is the
    connection it was published against (without the secret). A snapshot of it is kept in a run."""

    model_config = ConfigDict(frozen=True)

    tool_id: str
    version: int
    endpoint: ToolEndpoint
    path: str | None = Field(default=None, description="HTTP: the path under `base_url`.")
    remote_tool: str | None = Field(default=None, description="MCP: the tool on the server.")
    description: str
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None = None
    annotations: dict[str, JsonValue] | None = None
    writes: bool = False
    reads_private: bool
    reads_untrusted: bool
    sends_out: bool
    timeout_s: int = TIMEOUT_DEFAULT_S
    input_schema_sha256: str = ""
    published: bool = True
    """Whether the version may be pinned (published, or its tool was never published)."""

    @property
    def name(self) -> str:
        return tool_name(self.tool_id)

    @property
    def ref(self) -> str:
        """`custom.<id>@<version>`, the `Agentic-Tool` header."""
        return f"{self.name}@{self.version}"


type OnCustomRequest = Callable[
    [str | None, str, dict[str, JsonValue], dict[str, JsonValue]], Awaitable[None]
]
"""Called after each call of a user tool with the node id, the tool, the arguments (only for the
engine to find the call's id; never logged) and the request's facts."""


class PinnedCustomTools:
    """The user tools one run is pinned to, read once when the run is created: the version of
    each `custom.<id>` and the snapshot a call needs. The workflow pins each tool once, so the
    name decides the version; the engine and the executor both read it here."""

    def __init__(self, versions: Iterable[CustomToolVersionData] = ()) -> None:
        self._by_name: dict[str, CustomToolVersionData] = {}
        for v in versions:
            self._by_name[v.name] = v
        self.on_request: OnCustomRequest | None = None
        """The engine's hook, which writes `custom_tool_request`."""

    async def requested(
        self,
        node_id: str | None,
        tool: str,
        arguments: dict[str, JsonValue],
        info: dict[str, JsonValue],
    ) -> None:
        """What the executor calls after each call: passed on to the engine's hook."""
        if self.on_request is not None:
            await self.on_request(node_id, tool, arguments, info)

    def __bool__(self) -> bool:
        return bool(self._by_name)

    def get(self, name: str) -> CustomToolVersionData | None:
        return self._by_name.get(name)

    def names(self) -> list[str]:
        return sorted(self._by_name)

    def versions(self) -> list[CustomToolVersionData]:
        return [self._by_name[n] for n in self.names()]

    def writing(self) -> frozenset[str]:
        """The names of the pinned tools that write."""
        return frozenset(n for n, v in self._by_name.items() if v.writes)

    def connections(self) -> list[str]:
        return sorted({v.endpoint.connection_id for v in self._by_name.values()})

    def column(self) -> dict[str, JsonValue]:
        """What `runs.custom_tools` holds: `{pins: {name: version}, versions: [snapshot]}`."""
        return custom_tools_column(self.versions()) or {}

    @classmethod
    def from_column(cls, stored: Mapping[str, JsonValue] | None) -> "PinnedCustomTools":
        if not stored:
            return cls()
        raw = stored.get("versions")
        if not isinstance(raw, list):
            return cls()
        return cls(CustomToolVersionData.model_validate(item) for item in raw)


def custom_tools_column(
    versions: Iterable[CustomToolVersionData],
) -> dict[str, JsonValue] | None:
    """The value of `runs.custom_tools` for `versions`; `None` when a run pins none."""
    found = sorted(versions, key=lambda v: v.name)
    if not found:
        return None
    return {
        "pins": {v.name: v.version for v in found},
        "versions": [v.model_dump(mode="json") for v in found],
    }

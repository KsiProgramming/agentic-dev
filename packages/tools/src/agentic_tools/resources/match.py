"""Whether a node's grants allow a URI (15.9), and what is sent for it.

A `uri` grant matches exactly. A `uri_template` grant matches when the URI fits the template and
every value is safe, and what is sent is the URI rebuilt from the template and the matched
values: the SDK's `match` accepts extra query parameters and a `{name}` holding an encoded `/`,
so the agent's own words never reach the server.
"""

from collections.abc import Sequence
from urllib.parse import unquote

from mcp.shared.uri_template import UriTemplate

from agentic_runtime.mcp_resources import URI_MAX, ResourceGrant

_MULTI_SEGMENT = frozenset({"+", "#"})
"""The operators whose value may hold `/` (RFC 6570 reserved and fragment expansion)."""
_DECODE_ROUNDS = 5


def match_grant(
    grants: Sequence[ResourceGrant], connection: str, uri: str
) -> tuple[ResourceGrant, str] | None:
    """The grant of `grants` that allows `uri` on `connection`, and the URI to send; `None` when
    none does. Exact grants are tried first."""
    mine = [g for g in grants if g.connection == connection]
    for grant in mine:
        if grant.uri is not None and grant.uri == uri:
            return grant, uri
    if len(uri) > URI_MAX:
        return None
    for grant in mine:
        if grant.uri_template is None:
            continue
        sent = _rebuilt(grant.uri_template, uri)
        if sent is not None:
            return grant, sent
    return None


def _rebuilt(template: str, uri: str) -> str | None:
    try:
        parsed = UriTemplate.parse(template)
        values = parsed.match(uri)
        if values is None:
            return None
        operators = {v.name: v.operator for v in parsed.variables}
        for name, value in values.items():
            items = value if isinstance(value, list) else [value]
            if not all(_safe(item, operators.get(name, "")) for item in items):
                return None
        sent = parsed.expand(values)
        # What is sent must mean what was checked.
        return sent if parsed.match(sent) == values else None
    except ValueError:
        return None


def _safe(value: str, operator: str) -> bool:
    """Whether a matched value can go into a URI: not empty, and, however often it is percent
    decoded, no `..` or `.` segment, no backslash or control character, and no `/` unless its
    operator spans segments (where it may not lead or be doubled, and no `?` or `#` may start a
    query or fragment of its own)."""
    seen = value
    for _ in range(_DECODE_ROUNDS):
        if not _plain(seen, operator):
            return False
        decoded = unquote(seen)
        if decoded == seen:
            return True
        seen = decoded
    return False


def _plain(value: str, operator: str) -> bool:
    if not value or value == "." or ".." in value or "\\" in value or not value.isprintable():
        return False
    if operator in _MULTI_SEGMENT:
        # A server that joins paths would read `/etc` from its root, and normalises `.` away.
        segments = value.removesuffix("/").split("/")
        if any(s in ("", ".") for s in segments):
            return False
        return "?" not in value and "#" not in value
    # A query value may hold `?`, `#` or `&`: expanding encodes them.
    return "/" not in value

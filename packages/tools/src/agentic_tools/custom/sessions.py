"""The MCP sessions of one run, one per connection, shared by the user tools (15.4) and
`resources.read` (15.9) and closed with the run."""

import logging
from collections.abc import Callable

from pydantic import SecretStr

from agentic_runtime.custom_tools import ToolEndpoint

from .mcp import McpSession
from .net import GuardPolicy

log = logging.getLogger("agentic_tools.custom")

type McpSessionFactory = Callable[[ToolEndpoint, SecretStr | None, str], McpSession]


def _default(policy: GuardPolicy) -> McpSessionFactory:
    def make(endpoint: ToolEndpoint, secret: SecretStr | None, run_id: str) -> McpSession:
        return McpSession(endpoint, secret, policy, run_id=run_id)

    return make


class McpSessions:
    def __init__(
        self, policy: GuardPolicy, *, run_id: str = "", factory: McpSessionFactory | None = None
    ) -> None:
        self._run_id = run_id
        self._factory = factory or _default(policy)
        self._sessions: dict[str, McpSession] = {}

    def get(self, endpoint: ToolEndpoint, secret: SecretStr | None) -> McpSession:
        key = endpoint.connection_id
        if key not in self._sessions:
            self._sessions[key] = self._factory(endpoint, secret, self._run_id)
        return self._sessions[key]

    async def aclose(self) -> None:
        sessions, self._sessions = list(self._sessions.values()), {}
        for session in sessions:
            try:
                await session.aclose()
            except Exception:
                log.debug("closing an MCP session failed", exc_info=True)

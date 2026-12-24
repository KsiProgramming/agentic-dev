"""Checking the MCP resources a spec grants (15.9).

The engine's checks are synchronous, so the kinds of the workspace's tool connections are read
first and handed over as a `ConnectionCatalogue`, as the skills are (`spec.skills`). With none
given the workspace has no connection, so every grant is refused: a caller that forgets to load
them fails closed. `resource_grants` is what a run keeps (`runs.mcp_resources`).
"""

from collections.abc import Mapping

from pydantic import JsonValue

from agentic_engine.spec.models import AgentNode, IssueCode, Node, ValidationIssue, iter_nodes
from agentic_runtime.mcp_resources import uri_problem

type ConnectionCatalogue = Mapping[str, str]
"""The workspace's tool connections: each id and its kind (`http` or `mcp`)."""


def resource_grants(root: Node) -> dict[str, list[dict[str, JsonValue]]]:
    """Each agent under `root` with grants, by its id, with them as written (the author's
    description included, which the agent is told). `root` is the expanded tree."""
    found: dict[str, list[dict[str, JsonValue]]] = {}
    for _, node in iter_nodes(root):
        if isinstance(node, AgentNode) and node.resources:
            found[node.id] = [g.model_dump(mode="json", exclude_none=True) for g in node.resources]
    return found


def resource_issues(root: Node, connections: ConnectionCatalogue) -> list[ValidationIssue]:
    """The grant issues of every agent under `root`, on `<path>.resources[i]`, in run order:
    `unknown_tool_connection`, `connection_not_mcp`, `resource_uri_invalid` and
    `duplicate_resource`."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, AgentNode):
            continue
        seen: set[tuple[str, bool, str]] = set()
        for i, grant in enumerate(node.resources or []):
            found: list[tuple[IssueCode, str]] = []
            kind = connections.get(grant.connection)
            if kind is None:
                why = f"the workspace has no tool connection {grant.connection!r}"
                found.append(("unknown_tool_connection", why))
            elif kind != "mcp":
                why = (
                    f"connection {grant.connection!r} is not an MCP server, so it has no resources"
                )
                found.append(("connection_not_mcp", why))
            if problem := uri_problem(grant):
                found.append(("resource_uri_invalid", f"{grant.target[:200]!r}: {problem}"))
            key = (grant.connection, grant.uri is not None, grant.target)
            if key in seen:
                found.append(("duplicate_resource", f"{grant.target[:200]!r} is granted twice"))
            seen.add(key)
            issues += [
                ValidationIssue(
                    code=code,
                    path=f"{path}.resources[{i}]",
                    node_id=node.id,
                    message=f"agent {node.id!r} at {path}: {why}",
                )
                for code, why in found
            ]
    return issues

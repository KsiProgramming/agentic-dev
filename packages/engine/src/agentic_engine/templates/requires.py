"""The connections a spec needs (5.7, 9.9): `requires_of(spec)`.

The server-side mirror of the web's `workflowRequires` (`web/src/runs/new-run/readiness.ts`): the
run sheet checks a stored workflow's connections in the browser, and `GET /templates` says the
same for a workspace template. `schemas/fixtures/workflow-requires.json` is read by a test on
each side, so the two cannot drift.
"""

from agentic_engine.spec import REPO_TOOL_PREFIXES, AgentNode, OrchestratorNode, WorkflowSpec
from agentic_engine.spec.models import iter_nodes, node_tools
from agentic_engine.templates import Requirement

JIRA_TOOL_PREFIX = "jira."


def requires_of(spec: WorkflowSpec) -> list[Requirement]:
    """The connections `spec` needs, in the order `claude`, `github`, `jira`: Claude when a node
    is an agent (an orchestrator's hub is one), GitHub when a node names a tool that works on the
    run's repo (`REPO_TOOL_PREFIXES`) and Jira when one names a `jira.*` tool."""
    nodes = [node for _, node in iter_nodes(spec.root)]
    tools = [tool for node in nodes for tool in node_tools(node)]
    requires: list[Requirement] = []
    if any(isinstance(node, AgentNode | OrchestratorNode) for node in nodes):
        requires.append("claude")
    if any(tool.startswith(REPO_TOOL_PREFIXES) for tool in tools):
        requires.append("github")
    if any(tool.startswith(JIRA_TOOL_PREFIX) for tool in tools):
        requires.append("jira")
    return requires

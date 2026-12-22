"""Checking the skills a spec attaches (15.3).

The engine's checks are synchronous, so the skills a document names (and those named in the
workflows it calls) are read first, by `skill_refs`, and handed over as a `SkillCatalogue`, the way
`load_subflows` hands over the workflows a spec calls. `skill_issues` reports on each agent's
`skills[i]`: `unknown_skill`, `skill_unpublished`, `duplicate_skill` and `skill_tool_not_granted`.
A skill never grants a tool: the node's own `tools` must hold every tool the skill needs.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import cast

from pydantic import JsonValue

from agentic_engine.spec.models import AgentNode, IssueCode, Node, ValidationIssue, iter_nodes
from agentic_runtime.skills import SkillRef


@dataclass(frozen=True)
class SkillEntry:
    """One stored skill version, as a check needs it: the platform `tools` it needs and whether it
    may be attached (`attachable`: it is published, or its skill was never published, as a
    composite's drafts are, 6.6)."""

    tools: tuple[str, ...] = ()
    attachable: bool = True


type SkillCatalogue = Mapping[tuple[str, int], SkillEntry]
"""The stored skill versions a check may use, by `(skill id, version)`. A version the workspace
does not have is not in it."""


def skill_uses(raw: object) -> Iterator[tuple[str, str, int]]:
    """The `(node id, skill id, version)` of every skill every agent in the decoded document
    `raw` attaches, as written (malformed ones left out). Workflows it calls are not read."""
    match raw:
        case {"type": "agent", "id": str() as node_id, "skills": list()}:
            for item in cast("list[object]", cast("dict[str, object]", raw)["skills"]):
                match item:
                    case {"id": str() as skill_id, "version": int() as version} if not isinstance(
                        version, bool
                    ):
                        yield node_id, skill_id, version
                    case _:
                        pass
        case dict():
            for value in cast(dict[str, object], raw).values():
                yield from skill_uses(value)
        case list():
            for value in cast(list[object], raw):
                yield from skill_uses(value)
        case _:
            pass


def skill_refs(raw: object) -> Iterator[tuple[str, int]]:
    """The `(skill id, version)` every agent in the decoded document `raw` attaches, as written
    (malformed ones left out): read before a check, which is synchronous."""
    for _, skill_id, version in skill_uses(raw):
        yield skill_id, version


def node_skills(node: Node) -> list[SkillRef]:
    """The skills `node` attaches: an agent's `skills`, nothing for any other node."""
    return list(node.skills or []) if isinstance(node, AgentNode) else []


def skill_pins(root: Node) -> dict[str, list[dict[str, JsonValue]]]:
    """Each agent under `root` that attaches skills, by its id, with its pins as `[{id, version}]`:
    what a run keeps (`runs.skills`). `root` is the expanded tree, so a called workflow's agents
    are here under the ids they run as."""
    found: dict[str, list[dict[str, JsonValue]]] = {}
    for _, node in iter_nodes(root):
        if refs := node_skills(node):
            found[node.id] = [{"id": r.id, "version": r.version} for r in refs]
    return found


def skill_issues(root: Node, catalogue: SkillCatalogue) -> list[ValidationIssue]:
    """The skill issues of every agent under `root`, on `<path>.skills[i]`, in run order.

    `unknown_skill`: the workspace has no such version. `skill_unpublished`: the version is a
    draft of a skill that has a published one. `duplicate_skill`: the node attaches a skill twice,
    at any versions. `skill_tool_not_granted`: the skill needs a tool the node's `tools` does not
    grant."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if isinstance(node, AgentNode):
            issues += _agent_issues(path, node, catalogue)
    return issues


def _agent_issues(path: str, node: AgentNode, catalogue: SkillCatalogue) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    seen: set[str] = set()
    for i, ref in enumerate(node.skills or []):
        at = f"{path}.skills[{i}]"
        found: list[tuple[IssueCode, str]] = []
        entry = catalogue.get((ref.id, ref.version))
        if ref.id in seen:
            found.append(
                (
                    "duplicate_skill",
                    f"skill {ref.id!r} is attached twice; attach a skill once, at one version",
                )
            )
        elif entry is None:
            why = f"the workspace has no skill {ref.id!r} at version {ref.version}"
            found.append(("unknown_skill", why))
        else:
            if not entry.attachable:
                why = (
                    f"skill {ref.id!r} version {ref.version} is a draft; {ref.id!r} has a "
                    "published version, so pin one of its published versions, or publish this one"
                )
                found.append(("skill_unpublished", why))
            for tool in entry.tools:
                if tool not in node.tools:
                    why = (
                        f"skill {ref.id!r} needs the tool {tool}, which this agent's `tools` "
                        "does not grant; a skill never grants a tool, so add it to `tools`"
                    )
                    found.append(("skill_tool_not_granted", why))
        seen.add(ref.id)
        issues += [
            ValidationIssue(
                code=code,
                path=at,
                node_id=node.id,
                message=f"agent {node.id!r} at {path}: {why}",
            )
            for code, why in found
        ]
    return issues

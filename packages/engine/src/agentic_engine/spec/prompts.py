"""Checking the team prompts a spec takes instructions from (15.9).

As the skills (`spec.skills`): the stored versions are read first and handed over as a
`PromptCatalogue`; with none given every prompt is `unknown_prompt`. Only a published version may
be used: its text ranks as the node's own instructions, so a person published it. `prompt_pins`
is what a run keeps (`runs.prompts`).
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import cast

from pydantic import JsonValue

from agentic_engine.spec.models import AgentNode, IssueCode, Node, ValidationIssue, iter_nodes


@dataclass(frozen=True)
class PromptEntry:
    """One stored prompt version, as a check needs it: its arguments as `(name, required)` and
    whether it is published."""

    arguments: tuple[tuple[str, bool], ...] = ()
    published: bool = True


type PromptCatalogue = Mapping[tuple[str, int], PromptEntry]
"""The stored prompt versions a check may use, by `(prompt id, version)`."""


def prompt_refs(raw: object) -> Iterator[tuple[str, int]]:
    """The `(prompt id, version)` every agent in the decoded document `raw` takes instructions
    from, as written (malformed ones left out): read before a check, which is synchronous."""
    match raw:
        case {
            "type": "agent",
            "instructions_from": {"prompt": str() as prompt, "version": int() as version},
        } if not isinstance(version, bool):
            yield prompt, version
        case dict():
            for value in cast(dict[str, object], raw).values():
                yield from prompt_refs(value)
        case list():
            for value in cast(list[object], raw):
                yield from prompt_refs(value)
        case _:
            pass


def prompt_pins(root: Node) -> dict[str, dict[str, JsonValue]]:
    """Each agent under `root` that takes its instructions from a prompt, by its id, with its
    `{prompt, version, arguments}`."""
    found: dict[str, dict[str, JsonValue]] = {}
    for _, node in iter_nodes(root):
        if isinstance(node, AgentNode) and node.instructions_from is not None:
            found[node.id] = node.instructions_from.model_dump(mode="json")
    return found


def prompt_issues(root: Node, catalogue: PromptCatalogue) -> list[ValidationIssue]:
    """The prompt issues of every agent under `root`, on `<path>.instructions_from`, in run
    order: `unknown_prompt`, `prompt_unpublished`, `prompt_argument_missing` (a required one has no
    value, or an empty one) and `prompt_argument_unknown`."""
    issues: list[ValidationIssue] = []
    for path, node in iter_nodes(root):
        if not isinstance(node, AgentNode) or (ref := node.instructions_from) is None:
            continue
        found: list[tuple[IssueCode, str]] = []
        entry = catalogue.get((ref.prompt, ref.version))
        if entry is None:
            why = f"the workspace has no prompt {ref.prompt!r} at version {ref.version}"
            found.append(("unknown_prompt", why))
        else:
            if not entry.published:
                why = f"prompt {ref.prompt!r} version {ref.version} is a draft; publish it first"
                found.append(("prompt_unpublished", why))
            declared = dict(entry.arguments)
            for name, required in entry.arguments:
                if required and not ref.arguments.get(name, "").strip():
                    why = f"prompt {ref.prompt!r} requires the argument {name!r}"
                    found.append(("prompt_argument_missing", why))
            for name in ref.arguments:
                if name not in declared:
                    why = f"prompt {ref.prompt!r} has no argument {name!r}"
                    found.append(("prompt_argument_unknown", why))
        issues += [
            ValidationIssue(
                code=code,
                path=f"{path}.instructions_from",
                node_id=node.id,
                message=f"agent {node.id!r} at {path}: {why}",
            )
            for code, why in found
        ]
    return issues

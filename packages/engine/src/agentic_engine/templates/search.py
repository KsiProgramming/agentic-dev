"""Finding the template that fits a goal (9.6): a deterministic, lexical ranking.

No embeddings: only a handful of code templates exist, and a ranking that can be tested exactly
beats a fuzzy one at this size. The score adds up, per word of the query (counted once, at its best
match): a keyword of the template (`KEYWORD_POINTS`), a word of its name (`NAME_POINTS`) or of its
description (`DESCRIPTION_POINTS`); plus `INTENT_POINTS` for the wanted intent; minus
`MISSING_POINTS` for each connection the workspace lacks; plus a little for past successes. Ties
keep the order of `TEMPLATES`.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from pydantic import JsonValue

from agentic_engine.architect_catalog import first_sentence
from agentic_engine.spec import (
    AgentNode,
    GateNode,
    LoopNode,
    MapNode,
    Node,
    OrchestratorNode,
    ParallelNode,
    ReduceNode,
    RouterNode,
    SequenceNode,
    SubflowNode,
    ToolNode,
    router_routes,
)
from agentic_engine.templates import TEMPLATES, Intent, Template

KEYWORD_POINTS: Final = 3.0
NAME_POINTS: Final = 2.0
DESCRIPTION_POINTS: Final = 1.0
INTENT_POINTS: Final = 4.0
MISSING_POINTS: Final = 8.0
"""Each missing connection is worth more than a keyword match and an intent together: a template
that cannot run yet ranks below one that can, and says what it lacks."""
SUCCESS_POINTS: Final = 0.5
MAX_SUCCESS_POINTS: Final = 2.0

STOP_WORDS: Final = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "i",
        "in",
        "into",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "so",
        "that",
        "the",
        "their",
        "then",
        "this",
        "to",
        "we",
        "with",
        "you",
        "your",
        "please",
        "want",
        "need",
        "make",
        "can",
        "could",
        "should",
        "would",
        "just",
    ]
)
_WORD = re.compile(r"[a-z0-9]+")
_SUFFIXES: Final = ("ation", "ing", "ed", "es", "s")


def stem(word: str) -> str:
    """`word` without a common ending, so "documenting", "documents" and "documentation" meet."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    """The words of `text`, lowercase and stemmed, without stop words and repeats, in order."""
    found: list[str] = []
    for word in _WORD.findall(text.lower()):
        if len(word) < 2 or word in STOP_WORDS:
            continue
        if (root := stem(word)) not in found:
            found.append(root)
    return found


@dataclass(frozen=True)
class Ranked:
    """A template with its score, the words of the query that matched it, and the connections it
    needs that the workspace lacks."""

    template: Template[Any]
    score: float
    matched: tuple[str, ...]
    missing_connections: tuple[str, ...]


def rank_templates(
    query: str,
    intent: Intent | None = None,
    *,
    connections: Collection[str] = (),
    successes: Mapping[str, int] | None = None,
    extra: Sequence[Template[Any]] = (),
) -> list[Ranked]:
    """Every template, best first. `connections` is what the workspace has (`claude`, `github`,
    `jira`), `successes` each template's completed runs in it. `extra` are templates beyond the
    built-in ones (the workspace's own, 9.9), ranked with them and after them on a tie."""
    words = tokens(query)
    ranked: list[Ranked] = []
    for template in [*TEMPLATES, *extra]:
        keywords = {stem(k) for k in template.keywords}
        name = set(tokens(template.name))
        description = set(tokens(template.description))
        score = 0.0
        matched: list[str] = []
        for word in words:
            points = (
                KEYWORD_POINTS
                if word in keywords
                else NAME_POINTS
                if word in name
                else DESCRIPTION_POINTS
                if word in description
                else 0.0
            )
            if points:
                score += points
                matched.append(word)
        if intent is not None and intent in template.intents:
            score += INTENT_POINTS
        missing = tuple(r for r in template.requires if r not in connections)
        score -= MISSING_POINTS * len(missing)
        score += min((successes or {}).get(template.id, 0) * SUCCESS_POINTS, MAX_SUCCESS_POINTS)
        ranked.append(Ranked(template, score, tuple(matched), missing))
    # `sorted` is stable, so a tie keeps the order of TEMPLATES.
    return sorted(ranked, key=lambda r: -r.score)


@dataclass(frozen=True)
class OutlineNode:
    """One node of a template's default spec: its id, kind, how deep it sits, and the first line
    of what it is for."""

    id: str
    kind: str
    depth: int
    role: str | None

    def to_json(self) -> dict[str, JsonValue]:
        return {"id": self.id, "kind": self.kind, "depth": self.depth, "role": self.role}


def template_outline(
    template: Template[Any], parameters: Mapping[str, JsonValue] | None = None
) -> list[OutlineNode]:
    """The nodes of `template`'s spec built with `parameters` (the defaults when none), in run
    order, so the Architect can see what a template does before it starts from it. Raises
    `pydantic.ValidationError` for invalid parameters."""
    spec = template.build_spec(parameters or {})
    found: list[OutlineNode] = []
    _outline(spec.root, 0, found)
    return found


_ROLE_CHARS: Final = 120


def _role(node: Node) -> str | None:
    match node:
        case AgentNode():
            text = node.role
        case ReduceNode() if node.agent is not None:
            text = node.agent.role
        case OrchestratorNode():
            text = node.hub.role
        case ToolNode():
            text = node.tool
        case GateNode():
            text = node.title
        case RouterNode() if node.classifier is not None:
            text = node.classifier.instructions
        case _:
            return None
    return first_sentence(text, _ROLE_CHARS)


def _outline(node: Node, depth: int, found: list[OutlineNode]) -> None:
    found.append(OutlineNode(node.id, node.type, depth, _role(node)))
    children: list[Node] = []
    match node:
        case SequenceNode():
            children = list(node.steps)
        case LoopNode() | MapNode() | OrchestratorNode():
            children = [node.body]
        case ParallelNode():
            children = list(node.branches)
        case RouterNode():
            children = [route for _, _, route in router_routes(node, "")]
        case SubflowNode() if node.call is not None:
            children = [node.call]
        case _:
            pass
    for child in children:
        _outline(child, depth + 1, found)


__all__ = [
    "OutlineNode",
    "Ranked",
    "rank_templates",
    "stem",
    "template_outline",
    "tokens",
]

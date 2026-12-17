"""Commit provenance (14.1): the trailers every platform commit ends with.

`Agentic-Run`, `Agentic-Workflow` and `Agentic-Node` hold ids only, never a name, an email or
anything an agent wrote. They are added at commit time, in Python, so a commit and a merge go
through one path and no SHA changes after the commit. Lines an agent wrote that start with
`Agentic-` are removed first, so the platform's trailers are the only ones in a commit.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

RUN_KEY = "Agentic-Run"
WORKFLOW_KEY = "Agentic-Workflow"
NODE_KEY = "Agentic-Node"

# `<id>@v<n>` (a stored workflow), `<template>@template` (a built-in template) or `inline`.
_WORKFLOW_REF = re.compile(
    r"^(inline|[A-Za-z0-9][A-Za-z0-9_.-]{0,127}@(v[1-9][0-9]{0,8}|template))$"
)
# The writer key pattern of a branch (`agentic_sandbox.worktree`): a node id, or a task's writer.
_NODE = re.compile(r"^[a-z][a-z0-9_-]{0,62}(\.(?!lock$)[a-z][a-z0-9_-]{0,39})?$")
_AGENTIC_LINE = re.compile(r"^\s*agentic-", re.IGNORECASE)


def workflow_ref(
    workflow_id: str | None = None,
    version: int | None = None,
    template_id: str | None = None,
) -> str:
    """The `Agentic-Workflow` value: `<id>@v<n>` for a stored workflow, `<template>@template` for
    a built-in template, `inline` for a spec posted straight to the API."""
    if workflow_id is not None and version is not None:
        return f"{workflow_id}@v{version}"
    if template_id is not None:
        return f"{template_id}@template"
    return "inline"


@dataclass(frozen=True)
class Provenance:
    """Where a commit came from: the run, its workflow ref and the node that made the commit."""

    run_id: UUID
    workflow: str
    node: str

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, UUID):
            raise ValueError("the run id must be a UUID")
        if not _WORKFLOW_REF.match(self.workflow):
            raise ValueError(f"not a workflow ref: {self.workflow!r}")
        if not _NODE.match(self.node):
            raise ValueError(f"not a node key: {self.node!r}")

    def for_node(self, node: str) -> "Provenance":
        return Provenance(self.run_id, self.workflow, node)

    def trailers(self) -> list[tuple[str, str]]:
        return [(RUN_KEY, str(self.run_id)), (WORKFLOW_KEY, self.workflow), (NODE_KEY, self.node)]


def strip_agentic(message: str) -> str:
    """`message` without any line that starts with `Agentic-` (any case)."""
    lines = [line for line in message.splitlines() if not _AGENTIC_LINE.match(line)]
    return "\n".join(lines).strip()


def with_trailers(
    message: str, provenance: Provenance, extra: Sequence[tuple[str, str]] = ()
) -> str:
    """`message` with a blank line and the trailers: the platform's three, then `extra`. The
    message's own `Agentic-*` lines are dropped. A message that already ends in a trailer block
    gets the platform's trailers added to that block."""
    body = strip_agentic(message)
    trailers = [*provenance.trailers(), *extra]
    for key, value in trailers:
        if "\n" in key or "\n" in value or ":" in key:
            raise ValueError("a trailer is one line")
    block = "\n".join(f"{key}: {value}" for key, value in trailers)
    if _ends_in_trailers(body):
        return f"{body}\n{block}\n"
    return f"{body}\n\n{block}\n" if body else f"{block}\n"


_TRAILER_LINE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*: \S")


def _ends_in_trailers(body: str) -> bool:
    paragraphs = body.split("\n\n")
    if len(paragraphs) < 2:
        return False
    last = paragraphs[-1].splitlines()
    return bool(last) and all(_TRAILER_LINE.match(line) for line in last)


MAX_PR_BODY = 65536
"""GitHub's limit on a pull request's description."""


def is_node_key(value: str) -> bool:
    return _NODE.match(value) is not None


def provenance_section(
    run_id: UUID, run_url: str | None, workflow: str, nodes: Sequence[str]
) -> str:
    """The text `github.openPR` adds to a pull request's body (14.1): a readable line, then a
    trailer block (one `Agentic-Node` per node) that a squash merge using the pull request's
    description keeps. Ids only: nothing an agent wrote."""
    link = f"[{str(run_id)[:8]}]({run_url})" if run_url else f"`{run_id}`"
    names = ", ".join(f"`{n}`" for n in nodes) or "none"
    trailers = [(RUN_KEY, str(run_id)), (WORKFLOW_KEY, workflow)]
    trailers += [(NODE_KEY, n) for n in nodes]
    block = "\n".join(f"{k}: {v}" for k, v in trailers)
    return f"Opened by agentic-dev run {link} (workflow `{workflow}`; nodes: {names}).\n\n{block}"


def append_section(body: str, section: str, limit: int = MAX_PR_BODY) -> str:
    """`body` followed by `section`, the body trimmed so the whole stays within `limit`
    characters; the section is never cut."""
    body = body.rstrip()
    room = limit - len(section) - 2
    if len(body) > room:
        mark = "\n\n[...]"
        body = body[: max(room - len(mark), 0)].rstrip() + mark if room > len(mark) else ""
    return f"{body}\n\n{section}" if body else section

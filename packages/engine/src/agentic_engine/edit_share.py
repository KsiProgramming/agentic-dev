"""How much of an agent's work a person changed at a gate (14.3): a pure counting rule.

For each editable file of an approved gate, line by line (line endings normalised, any other
change counts):

- `agent`: the lines of `after` an agent's `repo.write_file` call wrote last, from 14.2's `why`
  ranges. A file with no `why`, or with `MAX_RANGES` ranges (it may be cut off), uses the plain
  `before`→`after` diff instead, and says so (`attribution: "diff"`).
- `kept`: agent lines found unchanged in the approved text; `edited`: agent lines the person
  rewrote or removed; `added`: lines the person wrote that rewrite no agent line.
- share edited = `(edited + added) / (agent + added)`, between 0 and 1.

Counts only: never file content.
"""

from collections.abc import Iterable, Sequence
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_engine.gate import FileChange, FileEdit
from agentic_engine.provenance_lines import MAX_RANGES, FileWhy

type Attribution = Literal["why", "diff"]


def _share(agent: int, edited: int, added: int) -> float | None:
    denominator = agent + added
    return None if denominator == 0 else (edited + added) / denominator


class FileEditCounts(BaseModel):
    """The counts of one file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    node_id: str
    attribution: Attribution
    agent: int
    kept: int
    edited: int
    added: int

    @property
    def share(self) -> float | None:
        return _share(self.agent, self.edited, self.added)


class EditCounts(BaseModel):
    """The totals of a gate (with its `files`), or of a run (`files` empty)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    gates: int = 0
    gates_unedited: int = 0
    files: int = 0
    files_skipped: int = 0
    diff_fallback: bool = False
    agent: int = 0
    kept: int = 0
    edited: int = 0
    added: int = 0
    by_file: list[FileEditCounts] = Field(default_factory=list[FileEditCounts])

    @property
    def share(self) -> float | None:
        return _share(self.agent, self.edited, self.added)


def _lines(text: str | None) -> list[str]:
    return text.replace("\r\n", "\n").splitlines(keepends=True) if text else []


def _agent_lines(before: list[str], after: list[str], why: FileWhy | None) -> tuple[set[int], bool]:
    """The 0-based lines of `after` the agent wrote, and whether they came from `why`."""
    if why is not None and len(why.ranges) < MAX_RANGES:
        lines: set[int] = set()
        for r in why.ranges:
            if r.last.kind == "call":
                lines.update(range(max(r.start, 1) - 1, min(r.end, len(after))))
        return lines, True
    lines = set()
    for tag, _, _, j1, j2 in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            lines.update(range(j1, j2))
    return lines, False


def count_file(
    before: str | None,
    after: str | None,
    why: FileWhy | None,
    approved: str | None,
    *,
    path: str = "",
    node_id: str = "",
) -> FileEditCounts:
    """The counts of a file that went `before` → `after` (the agent's work) → `approved`."""
    b, a = _lines(before), _lines(after)
    p = _lines(approved) if approved is not None else a
    agent_set, from_why = _agent_lines(b, a, why)
    agent_set = {i for i in agent_set if i < len(a)}
    edited = added = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, p, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        removed = sum(1 for i in range(i1, i2) if i in agent_set)
        edited += removed
        added += max(0, (j2 - j1) - removed)
    agent = len(agent_set)
    return FileEditCounts(
        path=path,
        node_id=node_id,
        attribution="why" if from_why else "diff",
        agent=agent,
        kept=agent - edited,
        edited=edited,
        added=added,
    )


def count_gate(changes: Sequence[FileChange], edits: Iterable[FileEdit]) -> EditCounts | None:
    """The counts of an approved gate, or `None` when it showed no editable file. Files without
    contents are only counted in `files_skipped`; an unedited file counts against its `after`."""
    chosen = {(e.node_id, e.path): e.content for e in edits}
    files: list[FileEditCounts] = []
    skipped = 0
    for c in changes:
        if not c.editable:
            skipped += 1
            continue
        files.append(
            count_file(
                c.before,
                c.after,
                c.why,
                chosen.get((c.node_id, c.path)),
                path=c.path,
                node_id=c.node_id,
            )
        )
    if not files:
        return None
    totals = _totals(files)
    return EditCounts(
        gates=1,
        gates_unedited=1 if totals[2] + totals[3] == 0 else 0,
        files=len(files),
        files_skipped=skipped,
        diff_fallback=any(f.attribution == "diff" for f in files),
        agent=totals[0],
        kept=totals[1],
        edited=totals[2],
        added=totals[3],
        by_file=files,
    )


def _totals(files: Iterable[FileEditCounts]) -> tuple[int, int, int, int]:
    fs = list(files)
    return (
        sum(f.agent for f in fs),
        sum(f.kept for f in fs),
        sum(f.edited for f in fs),
        sum(f.added for f in fs),
    )


def sum_counts(parts: Iterable[EditCounts]) -> EditCounts:
    """The run's totals over its counted gates (`by_file` dropped)."""
    ps = list(parts)
    return EditCounts(
        gates=sum(p.gates for p in ps),
        gates_unedited=sum(p.gates_unedited for p in ps),
        files=sum(p.files for p in ps),
        files_skipped=sum(p.files_skipped for p in ps),
        diff_fallback=any(p.diff_fallback for p in ps),
        agent=sum(p.agent for p in ps),
        kept=sum(p.kept for p in ps),
        edited=sum(p.edited for p in ps),
        added=sum(p.added for p in ps),
    )

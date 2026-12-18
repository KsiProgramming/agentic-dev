"""Which agent turn wrote each line of a gate's diff (14.2), by replaying the run's writes.

Agents change files only through `repo.write_file`, which takes the whole new text of a file, and
the event log keeps every call in full. So the lines of a branch's file can be explained after the
fact: replay each successful write, in order, over the file's `before` text, carrying for each line
the calls that wrote it, then compare the replay with the real `after`. A line no recorded call
explains is labelled (`merge`, `unrecorded`), never guessed.

Everything here is pure: the worker reads the events and the approvals and calls `attribute`. The
result, `FileWhy`, is line ranges on the `after` side plus the places lines were removed, so the
client can join it with whatever hunks its diff editor draws.
"""

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Final, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from agentic_engine.spec import Node, iter_nodes

MAX_RANGES: Final = 200
"""Line ranges a file's `why` keeps; the rest of the file shows its diff without markers."""

MAX_TOUCHED: Final = 10
"""Earlier writers a range lists; `touched_more` counts the rest."""

NOTE_CHARS: Final = 200
"""A turn's note is cut to this many characters."""

WRITE_FILE: Final = "repo.write_file"

type RefKind = Literal["call", "gate_edit", "merge", "unrecorded"]


class WhyRef(BaseModel):
    """What wrote some lines: a `call` (a `repo.write_file` of an agent's turn, with the turn's
    `note`), an approver's `gate_edit` (in gate pass `pass_`), the integration `merge`, or
    `unrecorded` (no recorded write explains them). `run_id` is set when it is another run (a
    rerun's carried step)."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    kind: RefKind
    run_id: str | None = None
    step: str | None = None
    seq: int | None = None
    call_id: str | None = None
    note: str | None = None
    pass_: int | None = Field(default=None, alias="pass")


class WhyRange(BaseModel):
    """Lines `start` to `end` of the `after` text (1-based, inclusive), all written by `last`
    and, before it, by `touched` (newest first, at most `MAX_TOUCHED`; `touched_more` more)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start: int
    end: int
    last: WhyRef
    touched: list[WhyRef] = Field(default_factory=list[WhyRef])
    touched_more: int = 0


class WhyRemoved(BaseModel):
    """Lines of `before` that are gone, which sat under line `after_line` of `after` (0: at the
    top), and who removed them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    after_line: int
    last: WhyRef
    touched: list[WhyRef] = Field(default_factory=list[WhyRef])


class FileWhy(BaseModel):
    """The why of one file of a gate's changes. A file without contents (binary, too large, past
    the limit) has `files_calls` instead: the calls that wrote its path."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ranges: list[WhyRange] = Field(default_factory=list[WhyRange])
    removed: list[WhyRemoved] = Field(default_factory=list[WhyRemoved])
    files_calls: list[WhyRef] | None = None


@dataclass(frozen=True)
class WriteCall:
    """A successful `repo.write_file` call: the `step` (node id) that made it in run `run_id`
    (`None` for this run), its event `seq`, its `call_id`, the file's new text, and the turn's
    `note` (`turn_note`)."""

    step: str
    seq: int
    call_id: str
    path: str
    content: str
    note: str | None = None
    run_id: str | None = None


@dataclass(frozen=True)
class GateEdit:
    """An approver's new text of a file of writer `node_id` at gate `gate`, in its pass `pass_`
    (from 1)."""

    gate: str
    pass_: int
    path: str
    content: str
    node_id: str = ""


type Write = WriteCall | GateEdit


def _ref(w: Write) -> WhyRef:
    if isinstance(w, GateEdit):
        return WhyRef.model_validate({"kind": "gate_edit", "step": w.gate, "pass": w.pass_})
    return WhyRef(
        kind="call", run_id=w.run_id, step=w.step, seq=w.seq, call_id=w.call_id, note=w.note
    )


def _lines(text: str | None) -> list[str]:
    return text.splitlines(keepends=True) if text else []


@dataclass
class _Line:
    text: str
    history: tuple[int, ...]  # indexes into the origins, oldest first
    base: int | None  # index in `before`, while the line is still the original's


def _unique(items: Iterable[int]) -> tuple[int, ...]:
    return tuple(dict.fromkeys(items))


def attribute(
    before: str | None, after: str, writes: Sequence[Write], *, merged: bool = False
) -> FileWhy:
    """The why of a file whose text went from `before` (`None` if it was added) to `after`,
    given the `writes` to that file in the order they happened. Lines the replay of `writes`
    does not explain are `merge` when `merged` (an integration branch), else `unrecorded`."""
    origins: list[WhyRef] = [_ref(w) for w in writes]
    unexplained = len(origins)
    origins.append(WhyRef(kind="merge" if merged else "unrecorded"))

    before_lines, after_lines = _lines(before), _lines(after)
    current = [_Line(t, (), i) for i, t in enumerate(before_lines)]
    deleted_by: dict[int, int] = {}  # base line → the write that removed it
    for idx, w in enumerate(writes):
        current = _replay(current, _lines(w.content), idx, deleted_by)

    # Compare the replay with the real file: what it does not explain gets the unexplained origin.
    final: list[_Line] = []
    matcher = SequenceMatcher(None, [x.text for x in current], after_lines, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            final += current[i1:i2]
            continue
        for x in current[i1:i2]:
            if x.base is not None:
                deleted_by.setdefault(x.base, unexplained)
        final += [_Line(t, (unexplained,), None) for t in after_lines[j1:j2]]

    ranges: list[WhyRange] = []
    removed: list[WhyRemoved] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(
        None, before_lines, after_lines, autojunk=False
    ).get_opcodes():
        if op == "equal":
            continue
        if j2 > j1:
            ranges += _ranges(final, j1, j2, origins)
        if i2 > i1:
            who = [deleted_by[b] for b in range(i1, i2) if b in deleted_by]
            if j2 > j1:  # rewritten, not only removed: the rewriters removed it
                who = _unique(h for x in final[j1:j2] for h in x.history[-1:])
            hist = _unique(who) or (unexplained,)
            removed.append(_removed(j1, hist, origins))
    return FileWhy(ranges=ranges[:MAX_RANGES], removed=removed[:MAX_RANGES])


def _replay(
    current: list[_Line], new: list[str], idx: int, deleted_by: dict[int, int]
) -> list[_Line]:
    """`current` after write `idx` made the file `new`: lines it kept carry their history; the
    ones it wrote have the history of the lines they replaced, then `idx`."""
    out: list[_Line] = []
    matcher = SequenceMatcher(None, [x.text for x in current], new, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            out += current[i1:i2]
            continue
        gone = current[i1:i2]
        for x in gone:
            if x.base is not None:
                deleted_by[x.base] = idx
        earlier = _unique(h for x in gone for h in x.history)
        out += [_Line(t, (*earlier, idx), None) for t in new[j1:j2]]
    return out


def _removed(after_line: int, hist: tuple[int, ...], origins: list[WhyRef]) -> WhyRemoved:
    refs = [origins[h] for h in reversed(hist)]
    return WhyRemoved(after_line=after_line, last=refs[0], touched=_dedupe(refs[1:])[:MAX_TOUCHED])


def _dedupe(refs: Sequence[WhyRef]) -> list[WhyRef]:
    seen: list[WhyRef] = []
    for r in refs:
        if r not in seen:
            seen.append(r)
    return seen


def _ranges(final: list[_Line], j1: int, j2: int, origins: list[WhyRef]) -> list[WhyRange]:
    """The ranges of lines `j1` to `j2` (0-based, end exclusive) that share one history."""
    out: list[WhyRange] = []
    start = j1
    for j in range(j1 + 1, j2 + 1):
        if j == j2 or final[j].history != final[start].history:
            refs = [origins[h] for h in reversed(final[start].history)]
            touched = _dedupe(refs[1:])
            out.append(
                WhyRange(
                    start=start + 1,
                    end=j,
                    last=refs[0],
                    touched=touched[:MAX_TOUCHED],
                    touched_more=max(0, len(touched) - MAX_TOUCHED),
                )
            )
            start = j
    return out


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def turn_note(events: Sequence[Mapping[str, object]], call_seq: int) -> str:
    """The note for the call at `call_seq` among its step's `events` (`seq`, `type`, `payload`
    of each, in order): the agent's last note before the call in its turn (streamed text that
    more work followed, as the console shows it; a `message` ends the turn), else the call's
    intent (`description`), else its mechanical line. Plain text, cut to `NOTE_CHARS`."""
    note: str | None = None
    pending = ""  # streamed text not yet followed by anything else
    call: Mapping[str, object] = {}
    for e in events:
        seq = e.get("seq")
        if not isinstance(seq, int):
            continue
        payload = _mapping(e.get("payload"))
        if seq == call_seq:
            call = payload
            note = _text(pending) or note
            break
        kind = e.get("type")
        if kind == "text_delta":
            chunk = payload.get("text")
            pending += chunk if isinstance(chunk, str) else ""
            continue
        if kind == "message":  # the answer that ended the earlier turn: it is not this one's note
            note, pending = None, ""
            continue
        note, pending = _text(pending) or note, ""
    if note is None:
        args = _mapping(call.get("arguments"))
        path = args.get("path")
        note = _text(args.get("description")) or (
            f"Wrote `{path}`" if isinstance(path, str) else "Wrote a file"
        )
    return _cut(re.sub(r"\s+", " ", note).strip())


def _cut(text: str) -> str:
    return text if len(text) <= NOTE_CHARS else text[: NOTE_CHARS - 1].rstrip() + "…"


@dataclass(frozen=True)
class BranchSources:
    """The nodes whose `repo.write_file` calls reach a branch: `nodes` (the branch's own writer
    and the writers it `start_from`, oldest first), or, for an integration branch, every task
    writer of its orchestrator (`prefix`), whose lines the merge may have produced (`merged`)."""

    nodes: tuple[str, ...] = ()
    prefix: str | None = None
    merged: bool = False

    def counts(self, node_id: str | None) -> bool:
        if node_id is None:
            return False
        return node_id in self.nodes or (
            self.prefix is not None and node_id.startswith(self.prefix)
        )


def branch_sources(root: Node, key: str, integrations: Collection[str] = ()) -> BranchSources:
    """Which nodes' writes reach the branch of writer `key`: its own (a node id or a task's
    writer key) and those of the writers it starts from (13.5), or, for the integration branch
    of an orchestrator, all its tasks' writers (6.3)."""
    if key in integrations:
        return BranchSources(prefix=f"{key}.", merged=True)
    starts: dict[str, str] = {}
    for _, n in iter_nodes(root):
        start = getattr(n, "start_from", None)
        if isinstance(start, str):
            starts[n.id] = start
    chain = [key]
    while (prev := starts.get(chain[-1])) is not None and prev not in chain:
        chain.append(prev)
    return BranchSources(tuple(reversed(chain)))

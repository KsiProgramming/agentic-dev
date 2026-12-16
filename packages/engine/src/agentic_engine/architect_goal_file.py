"""A goal file's outline and the citation check of a draft (9.11), pure.

The platform numbers a Markdown goal file's sections (`§1`, `§1.1`, `§2` ...), never the model, so
an id is deterministic and checkable, and the web shows the same ids from the same fixture
(`schemas/fixtures/goal-file-outline.json`). A draft's node says which part of the file it serves
by starting its `rationale` with `§n` tokens; `citation_issues` reports a node that has none
(`missing_citation`) or that names a section the file does not have (`unknown_section`).

Heading text and the file's text are data, written by people: nothing here interprets them.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import cast

from agentic_engine.spec.models import ValidationIssue

MAX_TITLE = 120
"""A section's title is cut at this many characters."""
MAX_HINT_SECTIONS = 12
MAX_HINT_TITLE = 40
CITATION_EXAMPLE = "§2.1, §3: Reads the code the acceptance criteria name."
CITATION_FORMAT = (
    "start the rationale with the section ids it serves from the goal file's outline, e.g. "
    f'"{CITATION_EXAMPLE}"'
)

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_CITATION = re.compile(r"§(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class Section:
    """One numbered section: `id` is `§1`, `§1.2` ...; the lines are 1-based and inclusive."""

    id: str
    level: int
    title: str
    start_line: int
    end_line: int

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "level": self.level,
            "title": self.title,
            "start_line": self.start_line,
            "end_line": self.end_line,
        }


def _clean(title: str) -> str:
    one_line = " ".join(title.split())
    return one_line[:MAX_TITLE]


def _headings(text: str) -> tuple[list[tuple[int, str, int]], int]:
    """`(level, title, line)` of each heading outside fenced code, and the number of lines."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    found: list[tuple[int, str, int]] = []
    fence: tuple[str, int] | None = None
    previous_is_text = False
    for number, line in enumerate(lines, start=1):
        opening = _FENCE.match(line)
        if fence is not None:
            closes = (
                opening and opening.group(1)[0] == fence[0] and len(opening.group(1)) >= fence[1]
            )
            if closes and not line.strip().strip(fence[0]):
                fence = None
            previous_is_text = False
            continue
        if opening:
            fence = (opening.group(1)[0], len(opening.group(1)))
            previous_is_text = False
            continue
        atx = _ATX.match(line)
        if atx:
            found.append((len(atx.group(1)), _clean(atx.group(2) or ""), number))
            previous_is_text = False
            continue
        underline = _SETEXT.match(line)
        if underline and previous_is_text:
            level = 1 if underline.group(1)[0] == "=" else 2
            found.append((level, _clean(lines[number - 2]), number - 1))
            previous_is_text = False
            continue
        previous_is_text = bool(line.strip()) and not line.startswith(("    ", "\t"))
    return found, len(lines) - (1 if lines[-1] == "" and len(lines) > 1 else 0)


def outline(text: str, name: str = "") -> list[Section]:
    """The numbered sections of a Markdown text: ATX and setext headings outside fenced code,
    numbered by their place (`§1`, `§1.1`, `§2`), a skipped level (a `###` under a `#`) taking
    the next number under its nearest parent. A text with no heading is one section, `§1`,
    titled with `name`."""
    headings, total = _headings(text)
    total = max(total, 1)
    if not headings:
        return [Section("§1", 1, _clean(name) or "File", 1, total)]
    stack: list[tuple[int, tuple[int, ...]]] = []
    counters: dict[tuple[int, ...], int] = {}
    numbered: list[tuple[str, int, str, int]] = []
    for level, title, line in headings:
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1] if stack else ()
        counters[parent] = counters.get(parent, 0) + 1
        path = (*parent, counters[parent])
        stack.append((level, path))
        numbered.append(("§" + ".".join(map(str, path)), level, title, line))
    sections: list[Section] = []
    for index, (section_id, level, title, line) in enumerate(numbered):
        end = total
        for _, later_level, _, later_line in numbered[index + 1 :]:
            if later_level <= level:
                end = later_line - 1
                break
        sections.append(Section(section_id, level, title, line, max(end, line)))
    return sections


def citations(rationale: str) -> list[str]:
    """The `§n` tokens of a rationale, in order, each once."""
    seen: list[str] = []
    for match in _CITATION.finditer(rationale):
        token = "§" + match.group(1)
        if token not in seen:
            seen.append(token)
    return seen


def outline_hint(sections: list[Section]) -> str:
    """The outline's ids on one line, each title and the list cut, for a refusal."""
    shown = [
        f"{s.id} {s.title[:MAX_HINT_TITLE]}{'…' if len(s.title) > MAX_HINT_TITLE else ''}"
        for s in sections[:MAX_HINT_SECTIONS]
    ]
    more = len(sections) - MAX_HINT_SECTIONS
    if more > 0:
        shown.append(f"… and {more} more ({sections[MAX_HINT_SECTIONS].id} to {sections[-1].id})")
    return "; ".join(shown)


def _rationales(spec: object, ids: Collection[str]) -> list[tuple[str, str, str]]:
    """`(path, id, rationale)` of each node of `ids` with a non-empty rationale, in document
    order."""
    found: list[tuple[str, str, str]] = []

    def walk(value: object, path: str) -> None:
        if isinstance(value, dict):
            node = cast(dict[str, object], value)
            node_id = node.get("id")
            reason = node.get("rationale")
            if (
                isinstance(node.get("type"), str)
                and isinstance(node_id, str)
                and node_id in ids
                and isinstance(reason, str)
                and reason.strip()
            ):
                found.append((path, node_id, reason))
            for key, child in node.items():
                walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(cast(list[object], value)):
                walk(child, f"{path}[{index}]")

    if isinstance(spec, dict):
        walk(cast(dict[str, object], spec).get("root"), "root")
    return found


def citation_issues(
    spec: object, node_ids: Collection[str], sections: list[Section]
) -> list[ValidationIssue]:
    """The citation problems of the nodes of `node_ids` that have a rationale: none cited
    (`missing_citation`), or a section the outline does not have (`unknown_section`). A node
    with no rationale is `missing_rationale`'s, not this check's."""
    known = {s.id for s in sections}
    hint = outline_hint(sections)
    issues: list[ValidationIssue] = []
    for path, node_id, reason in _rationales(spec, node_ids):
        cited = citations(reason)
        if not cited:
            issues.append(
                ValidationIssue(
                    code="missing_citation",
                    path=path,
                    node_id=node_id,
                    message=f"node {node_id!r}: {CITATION_FORMAT}. The sections: {hint}",
                )
            )
            continue
        for token in cited:
            if token not in known:
                issues.append(
                    ValidationIssue(
                        code="unknown_section",
                        path=path,
                        node_id=node_id,
                        message=f"node {node_id!r} cites {token}, which the goal file does not "
                        f"have; cite a section of its outline. The sections: {hint}",
                    )
                )
    return issues

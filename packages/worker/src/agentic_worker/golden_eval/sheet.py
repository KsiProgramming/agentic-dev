"""The scoring sheet (17.2): each output with its rubric and empty boxes, for a person to score
before seeing the judge's levels. No model is asked and no score is shown."""

import json
from collections.abc import Sequence
from typing import Any

from agentic_engine.golden import GoldenCase
from agentic_engine.golden.rubric import Rubric
from agentic_worker.golden_eval.collect import FINDINGS
from agentic_worker.golden_eval.material import Material, TextFile

HEAD = """# Scoring sheet

Score each output before you look at any judge score. For each criterion, read the four
descriptions and write one level, 0 to 3, between the brackets. A short note after the level
helps when you are not sure. The repository of each case is linked at its fixed commit.
"""


def _fenced(text: str) -> str:
    fence = "~~~~"
    while fence in text:
        fence += "~"
    return f"{fence}markdown\n{text.rstrip()}\n{fence}\n"


def _findings(text: str) -> str:
    """`findings.json` as a list: the same findings, easier to read."""
    try:
        report: Any = json.loads(text)
        lines = [
            f"- {f['severity']} {f['category']} `{f['path']}:{f.get('line') or '?'}` "
            f"({f['rule']}): {f['message']}"
            for f in report["findings"]
        ]
    except (ValueError, KeyError, TypeError):
        return _fenced(text)
    return _fenced("\n".join(lines) or "no finding")


def _file(file: TextFile) -> str:
    text = file.text or "(binary)"
    body = _findings(text) if file.path == FINDINGS else _fenced(text)
    return f"#### `{file.path}`\n\n{body}"


def scoring_sheet(entries: Sequence[tuple[GoldenCase, Rubric, Material]]) -> str:
    parts = [HEAD]
    for number, (case, rubric, material) in enumerate(entries, 1):
        asked = json.dumps(material.asked, indent=2, ensure_ascii=False)
        parts.append(
            f"## {number}. {case.id}\n\nRepository: {case.repo}/tree/{case.sha}\n\n"
            f"### What the run was asked for\n\n{_fenced(asked)}\n### Output\n"
        )
        parts += [_file(file) for file in material.output]
        parts.append("### Your levels\n")
        for criterion in rubric.criteria:
            levels = "".join(f"  - {n}: {text}\n" for n, text in enumerate(criterion.levels))
            parts.append(
                f"**{criterion.id}**: {criterion.question}\n\n{levels}\nLevel [ ]  Note:\n"
            )
    return "\n".join(parts)

"""Reading the golden set from `evals/` (17.1): cases, recordings and baselines, one folder per
template (`evals/<template id>/`). Plain files, no database."""

import fnmatch
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel

from agentic_engine.golden import (
    CaseSet,
    GoldenCase,
    GoldenHistory,
    GoldenReport,
    Recording,
)
from agentic_engine.golden.rubric import Rubric
from agentic_engine.templates import TEMPLATES

BASELINE: Final = "baseline.json"
RUBRIC: Final = "rubric.json"
HISTORY: Final = "history.json"
log = logging.getLogger(__name__)


class GoldenSetError(Exception):
    """The golden set on disk is not usable; `str(e)` says why."""


def find_root() -> Path:
    """`evals/` of the checkout this code is in."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "evals"
        if candidate.is_dir():
            return candidate
    raise GoldenSetError("evals/ was not found: pass --root")


def _read[T: BaseModel](path: Path, model: type[T]) -> T:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise GoldenSetError(f"{path.name} is not a valid {model.__name__}: {e}") from None


def _folders(root: Path) -> list[Path]:
    """The folders of `root` that hold golden cases: those named after a template."""
    return [root / t.id for t in TEMPLATES if (root / t.id / "cases").is_dir()]


def load_cases(root: Path, pattern: str = "*", set_name: CaseSet = "full") -> list[GoldenCase]:
    """The cases of `set_name` whose id matches the glob `pattern`, in the order of their ids."""
    cases: list[GoldenCase] = []
    seen: set[str] = set()
    for folder in _folders(root):
        for path in sorted((folder / "cases").glob("*.json")):
            case = _read(path, GoldenCase)
            if case.id != path.stem or case.template != folder.name:
                raise GoldenSetError(
                    f"{folder.name}/cases/{path.name}: the file holds case {case.id!r} of "
                    f"template {case.template!r}"
                )
            if case.id in seen:
                raise GoldenSetError(f"two cases are called {case.id!r}")
            seen.add(case.id)
            cases.append(case)
    return sorted(
        (c for c in cases if set_name in c.sets and fnmatch.fnmatchcase(c.id, pattern)),
        key=lambda c: c.id,
    )


def recording_path(root: Path, case: GoldenCase) -> Path:
    return root / case.template / "recordings" / f"{case.id}.json"


def load_recordings(root: Path, cases: Sequence[GoldenCase]) -> dict[str, Recording]:
    """The recording of each case that has one, by case id."""
    return {
        case.id: _read(path, Recording)
        for case in cases
        if (path := recording_path(root, case)).is_file()
    }


def load_baseline(root: Path, template: str) -> GoldenReport | None:
    path = root / template / BASELINE
    return _read(path, GoldenReport) if path.is_file() else None


def load_history(root: Path, template: str) -> GoldenHistory | None:
    path = root / template / HISTORY
    if not path.is_file():
        return None
    history = _read(path, GoldenHistory)
    if history.template != template:
        raise GoldenSetError(f"{template}/{HISTORY} is of template {history.template!r}")
    return history


def load_baselines(root: Path) -> dict[str, GoldenReport]:
    return {
        folder.name: report
        for folder in _folders(root)
        if (report := load_baseline(root, folder.name)) is not None
    }


def load_rubrics(root: Path) -> dict[str, Rubric]:
    """The judge's rubric of each template that has one, by template id (17.2)."""
    rubrics: dict[str, Rubric] = {}
    for folder in _folders(root):
        path = folder / RUBRIC
        if not path.is_file():
            continue
        rubric = _read(path, Rubric)
        if rubric.template != folder.name:
            raise GoldenSetError(f"{folder.name}/{RUBRIC} is of template {rubric.template!r}")
        rubrics[folder.name] = rubric
    return rubrics

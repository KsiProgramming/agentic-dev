"""Reading the evaluation set from `evals/architect/` (9.10): cases, recorded repo profiles,
recordings and the baseline. Plain files, no database."""

import fnmatch
import json
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from agentic_engine.architect_eval import ArchitectEvalCase, ArchitectEvalReport, Recording
from agentic_tools.repo.profile import RepoProfile
from agentic_worker.architect import GoalFile

BASELINE: Final = "baseline.json"


class ProfileDoc(BaseModel):
    """A repo profile recorded at a fixed commit: its `repo-profile.v1` facts, and the summary a
    model wrote for it, if one did (kept as written)."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    sha: str
    summary: str | None = None
    summary_model: str | None = None
    facts: RepoProfile


class EvalSetError(Exception):
    """The evaluation set on disk is not usable; `str(e)` says why."""


def find_root() -> Path:
    """`evals/architect/` of the checkout this code is in."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "evals" / "architect"
        if candidate.is_dir():
            return candidate
    raise EvalSetError("evals/architect/ was not found: run from a checkout of the repository")


def _read[T: BaseModel](path: Path, model: type[T]) -> T:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise EvalSetError(f"{path.name} is not a valid {model.__name__}: {e}") from None


def load_cases(root: Path, pattern: str = "*") -> list[ArchitectEvalCase]:
    """The cases whose id matches the glob `pattern`, by id."""
    cases = [_read(path, ArchitectEvalCase) for path in sorted((root / "cases").glob("*.json"))]
    return [c for c in cases if fnmatch.fnmatchcase(c.id, pattern)]


def load_goal_file(root: Path, case: ArchitectEvalCase) -> GoalFile:
    """The Markdown file of a case (9.11) from `evals/architect/files/`, as an upload."""
    assert case.goal_file is not None
    path = root / "files" / case.goal_file
    if not path.is_file():
        raise EvalSetError(f"case {case.id}: files/{case.goal_file} was not found")
    return GoalFile(name=case.goal_file, source="upload", text=path.read_text(encoding="utf-8"))


def load_profile(root: Path, name: str) -> ProfileDoc:
    return _read(root / "profiles" / f"{name}.json", ProfileDoc)


def load_recordings(root: Path) -> dict[str, Recording]:
    """The recordings by case id."""
    folder = root / "recordings"
    found = (
        [_read(path, Recording) for path in sorted(folder.glob("*.json"))]
        if folder.is_dir()
        else []
    )
    return {r.case: r for r in found}


def load_baseline(root: Path) -> ArchitectEvalReport | None:
    path = root / BASELINE
    return _read(path, ArchitectEvalReport) if path.is_file() else None


def write_json(path: Path, model: BaseModel) -> None:
    """`model` as indented JSON with LF line ends, keys in the model's order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(json.loads(model.model_dump_json()), indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")

"""A golden case (17.1): a template, its options, a repo at a fixed commit, and what a good run
of it produces. The checks are deterministic: no model reads them.

Cases live in `evals/<template id>/cases/<id>.json`, checked against
`schemas/golden-case.v1.json`."""

from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from agentic_engine.spec import GateNode, iter_nodes
from agentic_engine.templates import get_template
from agentic_runtime.findings import Category, Severity
from agentic_runtime.paths import glob_problem

COMPLETED: Final = "completed"
"""`ends` for a case whose run has no gate to stop at."""

type CaseSet = Literal["fast", "full"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpectedFinding(_Model):
    """A defect the run must report: scored, one item each."""

    path: str = Field(min_length=1)
    line: int | None = Field(default=None, ge=1, description="Unset: anywhere in the file.")
    tolerance: int = Field(default=3, ge=0, description="How far off the line may be.")
    categories: list[Category] = Field(min_length=1, description="Any one of them.")
    min_severity: Severity = "info"
    rule: str | None = Field(default=None, description="Scanners only: the engine's rule id.")
    package: str | None = Field(default=None, description="Dependency findings only.")


class Trap(_Model):
    """Something known to be fine: scored, one item each, held when nothing matches."""

    path: str = Field(description="A glob of repo paths (`**` for any depth).")
    category: Category
    min_severity: Severity = "info"

    @field_validator("path")
    @classmethod
    def _glob(cls, value: str) -> str:
        return _checked_glob(value)


class GoldenExpect(_Model):
    """What a good run produces."""

    ends: str = Field(
        min_length=1,
        description="`completed`, or the gate the run must stop at. Any other pause fails.",
    )
    only_changes: list[str] | None = Field(
        default=None, description="Globs: every changed file is under one of them."
    )
    unchanged: list[str] = Field(
        default_factory=list[str], description="Globs: no changed file matches one of them."
    )
    findings: list[ExpectedFinding] = Field(default_factory=list[ExpectedFinding])
    no_findings: list[Trap] = Field(default_factory=list[Trap])
    files: list[str] = Field(
        default_factory=list[str], description="Files the writer's branch must hold."
    )
    docs: bool = Field(
        default=False,
        description="Links in the generated pages resolve, and the repo paths they cite exist at "
        "the pinned commit.",
    )
    tests_pass: bool = Field(
        default=False, description="The gate's evidence pack reports `tests` as passed."
    )

    @field_validator("only_changes", "unchanged")
    @classmethod
    def _globs(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else [_checked_glob(v) for v in value]


class Usual(_Model):
    """What a run of the case usually takes, from the median of at least three runs (17.2): what
    the trajectory score measures a run against. A figure left out is not scored."""

    tool_calls: int | None = Field(default=None, ge=1)
    cost_usd: float | None = Field(default=None, gt=0)
    seconds: float | None = Field(default=None, gt=0, description="Active seconds.")


class GoldenCase(_Model):
    """One golden case: `evals/<template>/cases/<id>.json`."""

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=60)
    template: str
    parameters: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    input: str = ""
    repo: str = Field(pattern=r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    sets: list[CaseSet] = Field(min_length=1)
    expect: GoldenExpect
    min_score: float = Field(default=1.0, ge=0, le=1)
    usual: Usual | None = None
    min_trajectory: float | None = Field(
        default=None, ge=0, le=1, description="Unset: the trajectory score is only reported."
    )
    min_judge: float | None = Field(
        default=None, ge=0, le=1, description="Unset: the judge's score is only reported."
    )
    budget_usd: float = Field(gt=0)
    timeout_s: int = Field(gt=0)
    tags: list[str] = Field(default_factory=list[str])

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if "fast" in self.sets and "full" not in self.sets:
            raise ValueError("a case of the fast set is in the full set too")
        template = get_template(self.template)
        if template is None:
            raise ValueError(f"unknown template {self.template!r}")
        spec = template.build_spec(self.parameters)
        gates = {n.id: n for _, n in iter_nodes(spec.root) if isinstance(n, GateNode)}
        ends = self.expect.ends
        if ends != COMPLETED and ends not in gates:
            raise ValueError(f"`ends` is neither `completed` nor a gate of the workflow: {ends!r}")
        if self.expect.tests_pass:
            gate = gates.get(ends)
            if gate is None or gate.evidence is None or gate.evidence.checks.tests == "off":
                raise ValueError("`tests_pass` needs `ends` at a gate that has an evidence pack")
        return self


def _checked_glob(value: str) -> str:
    if problem := glob_problem(value):
        raise ValueError(f"{value!r} {problem}")
    return value

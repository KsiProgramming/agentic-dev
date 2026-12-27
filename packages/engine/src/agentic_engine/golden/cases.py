"""A golden case (17.1): a template, its options, a repo at a fixed commit, and what a good run
of it produces. The checks are deterministic: no model reads them.

Cases live in `evals/<template id>/cases/<id>.json`, checked against
`schemas/golden-case.v1.json`."""

import hashlib
import json
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from agentic_engine.spec import GateNode, WorkflowSpec, iter_nodes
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


class CaseBase(_Model):
    """What every golden case says: a repo at a fixed commit, what to ask and what a good run of
    it produces. A template's case (`GoldenCase`) adds the template; a team workflow's
    (`WorkflowCase`, 17.3) runs the saved version."""

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=60)
    input: str = ""
    repo: str = Field(pattern=r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    sets: list[CaseSet] = Field(default_factory=lambda: ["full"], min_length=1)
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


class GoldenCase(CaseBase):
    """One golden case: `evals/<template>/cases/<id>.json`."""

    template: str
    parameters: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    sets: list[CaseSet] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if "fast" in self.sets and "full" not in self.sets:
            raise ValueError("a case of the fast set is in the full set too")
        template = get_template(self.template)
        if template is None:
            raise ValueError(f"unknown template {self.template!r}")
        if problems := _spec_problems(self.expect, template.build_spec(self.parameters)):
            raise ValueError(problems[0])
        return self


class WorkflowCase(CaseBase):
    """A golden case of a stored workflow (17.3): no template and no parameters, the version
    runs as saved."""

    sealed: bool = Field(
        default=False,
        description="Only its name, result and runs are returned by the API. Chosen when the case "
        "is added and never undone.",
    )
    judge_reads: list[str] = Field(
        default_factory=list[str],
        max_length=50,
        description="Globs: the only repo files the judge reads, for a repo over the size cap.",
    )

    @field_validator("judge_reads")
    @classmethod
    def _reads(cls, value: list[str]) -> list[str]:
        return [_checked_glob(v) for v in value]

    @property
    def hash(self) -> str:
        """Changes with anything that changes how a run of the case goes or is judged: results of
        another hash say nothing about this case."""
        kept = self.model_dump(mode="json", exclude={"sealed", "sets", "tags"})
        text = json.dumps(kept, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def _spec_problems(expect: GoldenExpect, spec: WorkflowSpec) -> list[str]:
    """What in `expect` cannot hold for a run of `spec`."""
    gates = {n.id: n for _, n in iter_nodes(spec.root) if isinstance(n, GateNode)}
    problems: list[str] = []
    ends = expect.ends
    if ends != COMPLETED and ends not in gates:
        problems.append(f"`ends` is neither `completed` nor a gate of the workflow: {ends!r}")
    if expect.tests_pass:
        gate = gates.get(ends)
        if gate is None or gate.evidence is None or gate.evidence.checks.tests == "off":
            problems.append("`tests_pass` needs `ends` at a gate that has an evidence pack")
    return problems


def check_case(case: WorkflowCase, spec: WorkflowSpec, *, has_rubric: bool) -> list[str]:
    """Why `case` cannot be run on `spec` (a version's, with what it calls expanded), if it cannot.
    Asked when the case is saved and again when an evaluation starts, since a later version may
    drop a gate."""
    problems = _spec_problems(case.expect, spec)
    declared = spec.input
    if declared is not None and declared.kind != "text":
        what = "a Jira issue" if declared.kind == "jira_issue" else "a spec file"
        problems.append(f"the workflow's input is {what}, which a golden case cannot give yet")
    elif declared is not None and declared.required and not case.input.strip():
        problems.append("the workflow needs an input, and the case gives none")
    if case.min_judge is not None and not has_rubric:
        problems.append("`min_judge` needs a rubric on the workflow")
    return problems


def _checked_glob(value: str) -> str:
    if problem := glob_problem(value):
        raise ValueError(f"{value!r} {problem}")
    return value

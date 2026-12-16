"""An evaluation case of the Architect (9.10) and the checks of its `expect`.

A case is one JSON file in `evals/architect/cases/` (`schemas/architect-eval-case.v1.json`): a
goal (or a chat message), the repo it is for, the recorded profile of that repo, the workflow the
draft starts from and what a good draft must satisfy. The checks are deterministic and never read
by a model: each is a small pure function over the draft's final spec and how it ended. The write
rule is the validator's own (`publish_gate_issues`), not a copy of it.
"""

from collections.abc import Mapping
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from agentic_engine.architect_goal_file import Section, citation_issues
from agentic_engine.spec import iter_nodes, parse_spec
from agentic_engine.spec.models import publish_gate_issues

CASE_VERSION: Final = 1

CHECKS: Final = ("valid", "template", "kinds_include", "max_rounds", "writes_gated", "cites")
"""The names of the checks, in the order a case result lists them."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseBase(_Model):
    """Where the draft starts: a new workflow (`name`), or a stored spec (`spec`), with the
    person's unsaved edits (`pending_ops`) for a chat edit."""

    name: str | None = None
    spec: dict[str, JsonValue] | None = None
    pending_ops: list[dict[str, JsonValue]] | None = None

    @model_validator(mode="after")
    def _one_base(self) -> Self:
        if (self.name is None) == (self.spec is None):
            raise ValueError("a base is either a new workflow `name` or a stored `spec`")
        if self.pending_ops is not None and self.spec is None:
            raise ValueError("`pending_ops` go with a stored `spec`")
        return self


class Expect(_Model):
    """What a good draft satisfies. Only the checks a case names are made; `template` is checked
    when it is set at all, and `null` then means "no template"."""

    valid: bool = True
    """The draft ends `valid` (the default: a goal is always expected to be answered)."""
    template: str | None = None
    """The template the last round starts from (`from_template`), or `null` for none."""
    kinds_include: list[str] = Field(default_factory=list[str])
    """Node types the final spec contains (`agent`, `gate`, `loop`, ...)."""
    max_rounds: int | None = Field(default=None, ge=1, le=3)
    """The most rounds the draft may take."""
    writes_gated: bool | None = None
    """When `true`, every publish in the final spec is behind a gate (principle 3)."""
    cites: bool | None = None
    """When `true` (9.11), every node of the final spec cites a section of the case's goal file
    that exists: the draft's own check, `citation_issues`, run over the final spec."""


class ArchitectEvalCase(_Model):
    """One case of the evaluation set."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    kind: Literal["goal", "message"] = "goal"
    goal: str = Field(min_length=1, max_length=8000)
    """The goal; for a `message` case the person's chat message."""
    goal_file: str | None = Field(default=None, pattern=r"^[\w.-]+\.(md|markdown)$", max_length=128)
    """A Markdown file in `evals/architect/files/` that is the goal's file (9.11): the draft is
    given it and its outline, as a person's upload is."""
    repo: str = Field(pattern=r"^[\w.-]+/[\w.-]+$")
    profile: str = Field(min_length=1)
    """The profile file in `evals/architect/profiles/`, without `.json`."""
    base: CaseBase
    expect: Expect = Expect()
    tags: list[str] = Field(default_factory=list[str])

    @model_validator(mode="after")
    def _message_needs_stored_base(self) -> Self:
        if self.kind == "message" and self.base.spec is None:
            raise ValueError("a `message` case edits a stored workflow: give `base.spec`")
        if self.expect.cites and self.goal_file is None:
            raise ValueError("`expect.cites` needs a `goal_file` to cite")
        return self


def expects_template(expect: Expect) -> bool:
    """Whether the case names the template it should be based on (even `null`)."""
    return "template" in expect.model_fields_set


def node_kinds(spec: Mapping[str, JsonValue] | None) -> set[str]:
    """The node types of a spec; empty when it is missing or does not parse."""
    if spec is None:
        return set()
    try:
        root = parse_spec(spec).root
    except ValueError:
        return set()
    return {node.type for _, node in iter_nodes(root)}


def writes_gated(spec: Mapping[str, JsonValue] | None) -> bool:
    """Every publish of `spec` has a gate before it, by the validator's own rule. A missing spec
    is not gated: nothing was proven."""
    if spec is None:
        return False
    try:
        root = parse_spec(spec).root
    except ValueError:
        return False
    return not publish_gate_issues(root)


def cites_sections(
    spec: Mapping[str, JsonValue] | None, goal_outline: list[Section] | None
) -> bool:
    """At least one node of `spec` has a rationale, and every node that has one cites sections of
    the outline that exist, by the same check a draft's rounds make (a node of the base workflow
    that was never given a rationale is not one the draft added). A missing spec, or no outline,
    proves nothing."""
    if spec is None or goal_outline is None:
        return False
    try:
        root = parse_spec(spec).root
    except ValueError:
        return False
    explained = {node.id for _, node in iter_nodes(root) if (node.rationale or "").strip()}
    return bool(explained) and not citation_issues(dict(spec), explained, goal_outline)


def check_expectations(
    expect: Expect,
    *,
    status: str,
    rounds: int,
    spec: Mapping[str, JsonValue] | None,
    template: str | None,
    goal_outline: list[Section] | None = None,
) -> dict[str, bool]:
    """Whether each expectation the case names held for a draft that ended `status` after
    `rounds` rounds, with final `spec`, based on `template`; `goal_outline` is the outline of
    the case's goal file, for `cites`."""
    checks = {"valid": (status == "valid") == expect.valid}
    if expects_template(expect):
        checks["template"] = template == expect.template
    if expect.kinds_include:
        checks["kinds_include"] = set(expect.kinds_include) <= node_kinds(spec)
    if expect.max_rounds is not None:
        checks["max_rounds"] = 0 < rounds <= expect.max_rounds
    if expect.writes_gated:
        checks["writes_gated"] = writes_gated(spec)
    if expect.cites:
        checks["cites"] = cites_sections(spec, goal_outline)
    return checks

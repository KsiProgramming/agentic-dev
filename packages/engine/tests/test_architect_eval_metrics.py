"""The Architect's metrics and the checks of an evaluation case (9.10), over the shared fixture
`schemas/fixtures/architect-eval-metrics.json` and the cases of the promotion rule."""

import json
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from agentic_engine.architect_eval import (
    ArchitectEvalCase,
    CaseChecks,
    DraftRecord,
    Expect,
    Metric,
    RunOutcome,
    TurnDecision,
    case_result,
    changes_accepted_share,
    check_expectations,
    cost_vs_template,
    draft_cost,
    edit_distance,
    expectation_pass_rate,
    first_time_valid,
    rounds_to_valid,
    set_metrics,
    status_shares,
    stored_metrics,
    success_rate,
    template_hit_rate,
)
from agentic_engine.learning import Evidence, is_highly_rated

SCHEMAS = Path(__file__).resolve().parents[3] / "schemas" / "fixtures"
DATA = cast(
    dict[str, Any],
    json.loads((SCHEMAS / "architect-eval-metrics.json").read_text(encoding="utf-8")),
)
PROMOTION = cast(
    dict[str, Any], json.loads((SCHEMAS / "promotion-cases.json").read_text(encoding="utf-8"))
)


def figure(metric: Metric) -> list[float | int | None]:
    return [metric.value, metric.n]


@pytest.mark.parametrize("case", DATA["drafts"], ids=lambda c: c["name"])
def test_draft_metrics(case: dict[str, Any]) -> None:
    drafts = [DraftRecord(**r) for r in case["records"]]
    rounds = rounds_to_valid(drafts)

    assert figure(first_time_valid(drafts)) == case["first_time_valid"]
    assert figure(rounds.mean) == case["rounds_mean"]
    assert figure(rounds.median) == case["rounds_median"]
    assert {s: figure(m) for s, m in status_shares(drafts).items()} == case["shares"]
    assert figure(draft_cost(drafts)) == case["cost"]


@pytest.mark.parametrize("case", DATA["decisions"], ids=lambda c: c["name"])
def test_the_share_of_changes_accepted(case: dict[str, Any]) -> None:
    decisions = [TurnDecision(**r) for r in case["records"]]

    assert figure(changes_accepted_share(decisions)) == case["share"]


@pytest.mark.parametrize("case", DATA["outcomes"], ids=lambda c: c["name"])
def test_run_metrics(case: dict[str, Any]) -> None:
    outcomes = [RunOutcome(**r) for r in case["records"]]
    edits = edit_distance(outcomes)

    assert figure(edits.absolute) == case["edit_absolute"]
    assert figure(edits.ratio) == case["edit_ratio"]
    assert figure(edits.unedited) == case["unedited"]
    assert figure(success_rate(outcomes)) == case["success"]
    assert figure(cost_vs_template(outcomes)) == case["cost_vs_template"]


def test_the_success_rate_counts_as_the_promotion_rule_does() -> None:
    """On the promotion cases that have a share (3 or more counted runs), the rate is
    `completed / counted`, the same runs 9.9 looks at."""
    for case in PROMOTION["cases"]:
        evidence = Evidence(**case["evidence"])
        outcomes = [
            RunOutcome(
                draft_id=str(i),
                status="completed" if i < evidence.completed else "failed",
                finished_at=i,
                person_ops={},
                draft_ops_accepted=1,
                cost_usd=0,
                cancelled_by_person=i >= evidence.runs - evidence.cancelled_by_person,
            )
            for i in range(evidence.runs)
        ]
        # The cancelled runs are the last ones, so they are never counted as completed.
        rate = success_rate(outcomes)
        assert rate.n == evidence.counted, case["name"]
        if evidence.counted:
            assert rate.value == pytest.approx(evidence.completed / evidence.counted, abs=1e-4)
            if is_highly_rated(evidence) is True:
                assert (rate.value or 0) >= PROMOTION["thresholds"]["min_completed"]


def test_an_empty_report_is_all_null() -> None:
    metrics = stored_metrics([], [], [])
    dumped = metrics.model_dump(mode="json")

    assert dumped["first_time_valid"] == {"value": None, "n": 0}
    assert dumped["edit_distance"]["absolute"] == {"value": None, "n": 0}
    assert dumped["success_rate"] == {"value": None, "n": 0}
    assert dumped["cost_vs_template"] == {"value": None, "n": 0}
    assert dumped["changes_accepted_share"] == {"value": None, "n": 0}
    assert dumped["draft_cost_usd"] == {"value": None, "n": 0}


def test_empty_case_metrics_are_null() -> None:
    assert figure(expectation_pass_rate([])) == [None, 0]
    assert figure(template_hit_rate([])) == [None, 0]
    assert set_metrics([]).expectation_pass_rate == Metric()


# --- the checks of a case ---------------------------------------------------------------------

AGENT = {
    "type": "agent",
    "id": "a",
    "role": "R",
    "instructions": "Go.",
    "tools": ["repo.read_file"],
}
WRITER = {
    "type": "agent",
    "id": "writer",
    "role": "W",
    "instructions": "Write.",
    "tools": ["repo.write_file", "repo.commit"],
}
GATE = {"type": "gate", "id": "approve", "title": "Open the PR?"}
PUBLISH = {
    "type": "tool",
    "id": "publish",
    "tool": "github.openPR",
    "args": {"from_node": "writer", "title": "T"},
}


def spec_of(*steps: dict[str, Any]) -> dict[str, Any]:
    return {
        "spec_version": "0",
        "id": "wf",
        "name": "Workflow",
        "root": {"type": "sequence", "id": "main", "steps": list(steps)},
    }


def test_writes_gated_catches_an_ungated_push() -> None:
    expect = Expect(writes_gated=True)

    def held(spec: dict[str, Any]) -> bool:
        checks = check_expectations(expect, status="valid", rounds=1, spec=spec, template=None)
        return checks["writes_gated"]

    assert held(spec_of(AGENT)) is True, "no write at all is gated"
    assert held(spec_of(WRITER, GATE, PUBLISH)) is True
    assert held(spec_of(WRITER, PUBLISH)) is False, "a publish with no gate before it"


def test_a_draft_with_no_spec_proves_nothing_gated() -> None:
    checks = check_expectations(
        Expect(writes_gated=True, kinds_include=["gate"]),
        status="invalid",
        rounds=3,
        spec=None,
        template=None,
    )

    assert checks == {"valid": False, "kinds_include": False, "writes_gated": False}


def test_each_check_is_made_only_when_the_case_names_it() -> None:
    plain = check_expectations(Expect(), status="valid", rounds=2, spec=None, template="x")
    assert plain == {"valid": True}

    named = Expect.model_validate(
        {"template": None, "kinds_include": ["agent"], "max_rounds": 1, "valid": True}
    )
    checks = check_expectations(
        named, status="valid", rounds=2, spec=spec_of(AGENT), template="docs"
    )
    assert checks == {"valid": True, "template": False, "kinds_include": True, "max_rounds": False}


def test_a_case_expecting_an_invalid_draft_passes_when_it_is() -> None:
    assert check_expectations(
        Expect(valid=False), status="invalid", rounds=3, spec=None, template=None
    ) == {"valid": True}


def test_a_case_needs_a_stored_base_for_a_message_and_one_base_only() -> None:
    base: dict[str, Any] = {"id": "c1", "goal": "g", "repo": "a/b", "profile": "p"}
    with pytest.raises(ValidationError):
        ArchitectEvalCase.model_validate({**base, "kind": "message", "base": {"name": "N"}})
    with pytest.raises(ValidationError):
        ArchitectEvalCase.model_validate({**base, "base": {"name": "N", "spec": spec_of(AGENT)}})
    with pytest.raises(ValidationError):
        ArchitectEvalCase.model_validate({**base, "base": {"name": "N", "pending_ops": []}})
    with pytest.raises(ValidationError):
        ArchitectEvalCase.model_validate({**base, "base": {"name": "N"}, "stray": 1})


def test_a_case_result_and_the_set_metrics() -> None:
    case = ArchitectEvalCase.model_validate(
        {
            "id": "docs",
            "goal": "Document it",
            "repo": "a/b",
            "profile": "p",
            "base": {"name": "Docs"},
            "expect": {"template": "generate-docs"},
        }
    )
    first = case_result(
        case, status="valid", rounds=1, valid_round=1, spec=None, template="generate-docs"
    )
    second = case_result(
        case, status="valid", rounds=2, valid_round=2, spec=None, template="generate-docs"
    )
    third = case_result(
        case, status="invalid", rounds=3, valid_round=None, spec=None, template=None
    )

    metrics = set_metrics([first, second, third])

    assert (first.first_time_valid, second.first_time_valid, third.first_time_valid) == (
        True,
        False,
        False,
    )
    assert figure(metrics.first_time_valid) == [0.3333, 3]
    assert figure(metrics.expectation_pass_rate or Metric()) == [0.6667, 3]
    assert figure(metrics.template_hit_rate or Metric()) == [0.6667, 3]
    assert [c.passed for c in (first, second, third)] == [True, True, False]


def test_case_checks_group_by_name() -> None:
    cases = [CaseChecks({"valid": True, "template": True}), CaseChecks({"valid": True})]

    assert figure(template_hit_rate(cases)) == [1, 1]
    assert figure(expectation_pass_rate(cases)) == [1, 2]

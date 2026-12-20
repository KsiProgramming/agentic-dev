"""`run_record` on a workflow (14.5): the fields are optional, and prompts need the record on."""

import pytest
from pydantic import ValidationError

from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import ValidationIssue, validate_workflow
from agentic_engine.spec.models import WorkflowSpec, run_record_issues


def validate(raw: object) -> list[ValidationIssue]:
    return validate_workflow(
        raw, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="default"
    )


def document(**extra: object) -> dict[str, object]:
    agent = {"type": "agent", "id": "a", "role": "R", "instructions": "Go."}
    return {
        "spec_version": "0",
        "id": "w",
        "name": "W",
        "root": {"type": "sequence", "id": "seq", "steps": [agent]},
        **extra,
    }


@pytest.mark.parametrize("value", [None, {}, {"enabled": True}, {"include_prompts": True}])
def test_a_workflow_may_set_either_field_or_none(value: object) -> None:
    assert WorkflowSpec.model_validate(document(run_record=value)).run_record is not None or (
        value is None
    )
    assert validate(document(run_record=value)) == []


def test_prompts_in_a_record_that_is_turned_off_are_invalid_run_record() -> None:
    raw = document(run_record={"enabled": False, "include_prompts": True})

    with pytest.raises(ValidationError, match="include_prompts"):
        WorkflowSpec.model_validate(raw)
    [issue] = validate(raw)
    assert issue.code == "invalid_run_record"
    assert issue.path == "run_record.include_prompts"
    assert run_record_issues(None) == []


def test_unknown_run_record_fields_are_refused() -> None:
    assert validate(document(run_record={"enabled": True, "x": 1}))


def test_the_builder_sets_run_record_on_the_document() -> None:
    from pydantic import JsonValue

    from agentic_engine.spec.ops import SetParam, apply_ops

    value: JsonValue = {"enabled": True, "include_prompts": False}
    changed = apply_ops(document(), [SetParam(op="setParam", path="run_record", value=value)])

    assert changed["run_record"] == value
    assert validate(changed) == []

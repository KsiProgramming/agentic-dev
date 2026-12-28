"""17.3: the hash of the workflow a recording ran."""

from typing import Any

from agentic_engine.golden import workflow_hash
from agentic_engine.spec import WorkflowSpec


def spec(**change: Any) -> WorkflowSpec:
    agent = {"type": "agent", "id": "writer", "role": "writer", "instructions": "Write the docs."}
    return WorkflowSpec.model_validate(
        {"spec_version": "0", "id": "docs", "name": "Docs", "root": agent | change}
    )


def test_a_changed_instruction_changes_the_hash() -> None:
    assert workflow_hash(spec()) != workflow_hash(spec(instructions="Write them."))


def test_names_descriptions_rationales_and_written_defaults_do_not() -> None:
    before = spec()
    renamed = before.model_copy(update={"name": "Other", "description": "Else"})
    labelled = WorkflowSpec.model_validate(
        before.model_dump(by_alias=True)
        | {"input": {"label": "What?", "description": "d", "example": "e"}}
    )
    relabelled = WorkflowSpec.model_validate(
        before.model_dump(by_alias=True) | {"input": {"label": "Which?"}}
    )
    assert workflow_hash(renamed) == workflow_hash(before)
    assert workflow_hash(spec(rationale="Why.")) == workflow_hash(before)
    assert workflow_hash(spec(reads=[], model=None)) == workflow_hash(before)
    assert workflow_hash(labelled) == workflow_hash(relabelled)


def test_a_key_of_a_schema_that_an_agent_is_given_counts() -> None:
    def output(text: str) -> WorkflowSpec:
        return spec(output_schema={"type": "object", "description": text})

    assert workflow_hash(output("a")) != workflow_hash(output("b"))

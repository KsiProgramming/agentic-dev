"""The provenance helper (14.1): pure functions, plus a check with git itself."""

import subprocess
from uuid import uuid4

import pytest

from agentic_sandbox import Provenance, strip_agentic, with_trailers, workflow_ref

RUN = uuid4()


def parse(message: str) -> list[str]:
    done = subprocess.run(
        ["git", "interpret-trailers", "--parse"],
        input=message,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.splitlines()


def test_each_workflow_ref_form() -> None:
    assert workflow_ref("build", 3) == "build@v3"
    assert workflow_ref(template_id="sdd") == "sdd@template"
    assert workflow_ref() == "inline"


@pytest.mark.parametrize(
    ("workflow", "node"),
    [("build@v0", "w"), ("a b@v1", "w"), ("x@latest", "w"), ("inline", "W"), ("inline", "a\nb")],
)
def test_invalid_values_are_refused(workflow: str, node: str) -> None:
    with pytest.raises(ValueError, match="not a"):
        Provenance(RUN, workflow, node)


def test_a_task_writer_key_is_a_node() -> None:
    assert Provenance(RUN, "inline", "lead.task-1").node == "lead.task-1"


def test_agentic_lines_are_removed_in_any_case() -> None:
    text = "Fix\n\nAGENTIC-Run: x\n  agentic-node: y\nbody"
    assert strip_agentic(text) == "Fix\n\nbody"


def test_the_message_ends_with_the_three_trailers() -> None:
    out = with_trailers("Fix it", Provenance(RUN, "build@v3", "writer"))
    assert out == (
        f"Fix it\n\nAgentic-Run: {RUN}\nAgentic-Workflow: build@v3\nAgentic-Node: writer\n"
    )
    assert parse(out) == out.splitlines()[2:]


def test_a_message_that_already_ends_in_trailers_gets_one_block() -> None:
    out = with_trailers("Fix\n\nSigned-off-by: a", Provenance(RUN, "inline", "w"))
    assert parse(out) == [
        "Signed-off-by: a",
        f"Agentic-Run: {RUN}",
        "Agentic-Workflow: inline",
        "Agentic-Node: w",
    ]


def test_extra_trailers_follow_the_platforms() -> None:
    out = with_trailers("Edit", Provenance(RUN, "inline", "gate"), [("Edited-by", "reviewer")])
    assert parse(out)[-1] == "Edited-by: reviewer"


def test_a_trailer_is_one_line() -> None:
    with pytest.raises(ValueError, match="one line"):
        with_trailers("x", Provenance(RUN, "inline", "w"), [("Edited-by", "a\nb")])


def test_the_pr_section_names_the_run_record_when_it_is_planned() -> None:
    from agentic_sandbox.provenance import provenance_section

    plain = provenance_section(RUN, None, "inline", ["writer"])
    recorded = provenance_section(RUN, None, "inline", ["writer"], record=True)

    assert "run record" not in plain
    line = f"Its run record: `runs/{RUN}/` on the `agentic/runs/v1` branch, pushed if approved"
    assert line in recorded
    # The trailer block stays last, so a squash merge keeps it.
    assert recorded.endswith(f"Agentic-Run: {RUN}\nAgentic-Workflow: inline\nAgentic-Node: writer")
    assert recorded.replace(recorded.split("\n\n")[1] + "\n\n", "") == plain

"""The pull request body a plan expects once the tool has added its provenance section (14.1)."""

from agentic_runtime.plans import MAX_PR_BODY, PlanTarget, WritePlan, append_section, fill_for

SECTION = "Opened by agentic-dev run `x`.\n\nAgentic-Run: x"


def pr_plan(section: str | None, body: str | None = None) -> WritePlan:
    return WritePlan(
        tool="github.openPR",
        action="open_pr",
        summary="Open a pull request",
        target=PlanTarget(kind="repo", label="acme/hello", url=None),
        fields={"provenance": section, "body": body},
        body=body,
    )


def test_the_expected_body_has_the_section_the_tool_adds() -> None:
    filled = fill_for(pr_plan(SECTION), {"body": "Please review.", "title": "T"})
    assert filled["body"] == f"Please review.\n\n{SECTION}"


def test_a_plan_without_a_section_expects_the_body_as_it_is() -> None:
    assert fill_for(pr_plan(None), {"body": "Please review."})["body"] == "Please review."


def test_a_long_body_is_trimmed_and_the_section_kept() -> None:
    out = append_section("x" * MAX_PR_BODY, SECTION)
    assert len(out) <= MAX_PR_BODY and out.endswith(SECTION) and "[...]" in out
    assert append_section("", SECTION) == SECTION


def test_a_node_added_by_a_gate_edit_is_not_a_difference() -> None:
    """Found in the real Copilot run: the gate's edit commit adds the gate to the branch's nodes,
    so the section the tool adds after approval is not the one in the plan."""
    from agentic_runtime.plans import compare, same_plan

    before = f"{SECTION}\nAgentic-Node: writer"
    after = f"{SECTION}\nAgentic-Node: writer\nAgentic-Node: approve"
    plan = pr_plan(before, f"Review.\n\n{before}")
    again = pr_plan(after, f"Review.\n\n{after}")
    result = {"body": f"Review.\n\n{after}", "provenance": after}

    assert compare(plan, result, fill_for(plan, {"body": "Review."})) == []
    assert same_plan(plan, again) == []
    changed = {"body": f"Other.\n\n{after}", "provenance": after}
    assert [d.field for d in compare(plan, changed, fill_for(plan, {"body": "Review."}))] == [
        "body"
    ]


RECORD_LINE = (
    "Its run record: `runs/x/` on the `agentic/runs/v1` branch, pushed if approved at the gate."
)


def test_the_record_line_with_a_node_added_by_a_gate_edit_still_reads_as_planned() -> None:
    """14.5: the section names the run record when it is planned at the same gate."""
    from agentic_runtime.plans import compare, same_plan

    head = f"Opened by agentic-dev run `x`.\n\n{RECORD_LINE}\n\nAgentic-Run: x"
    before = f"{head}\nAgentic-Node: writer"
    after = f"{head}\nAgentic-Node: writer\nAgentic-Node: approve"
    plan = pr_plan(before, f"Review.\n\n{before}")
    result = {"body": f"Review.\n\n{after}", "provenance": after}

    assert compare(plan, result, fill_for(plan, {"body": "Review."})) == []
    assert same_plan(plan, pr_plan(after, f"Review.\n\n{after}")) == []


def record_plan(**fields: object) -> WritePlan:
    return WritePlan(
        tool="github.pushRunRecord",
        action="push_record",
        summary="Push the run record",
        target=PlanTarget(kind="repo", label="acme/hello"),
        fields={
            "repo": "acme/hello",
            "branch": "agentic/runs/v1",
            "path": "runs/x/",
            "include_prompts": False,
            "public": False,
        }
        | fields,  # type: ignore[operator]
        body="# Run x\n\n- Pull request: not yet\n",
        optional=True,
    )


def test_a_record_push_compares_only_its_branch_and_path() -> None:
    from agentic_runtime.plans import compare

    plan = record_plan()
    pushed = {
        "branch": "agentic/runs/v1",
        "path": "runs/x/",
        "commit": "c" * 40,
        "url": "https://github.com/acme/hello/blob/c/runs/x/summary.md",
        "already_recorded": True,
    }
    assert compare(plan, pushed, {}) == []
    moved = pushed | {"path": "runs/y/"}
    assert [d.field for d in compare(plan, moved, {})] == ["path"]


def test_a_record_planned_again_differs_only_in_its_branch_or_path() -> None:
    """The record's summary grows with every step and approval can change whether the repo is
    public or prompts go in: neither is a reason to stop the push."""
    from agentic_runtime.plans import same_plan

    plan = record_plan()
    again = record_plan(public=True, include_prompts=True).model_copy(
        update={"body": "# Run x\n\n- Pull request: https://github.com/acme/hello/pull/9\n"}
    )
    assert same_plan(plan, again) == []
    assert [d.field for d in same_plan(plan, record_plan(branch="other"))] == ["branch"]

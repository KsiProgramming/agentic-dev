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

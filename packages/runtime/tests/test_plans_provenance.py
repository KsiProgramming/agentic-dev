"""The pull request body a plan expects once the tool has added its provenance section (14.1)."""

from agentic_runtime.plans import MAX_PR_BODY, PlanTarget, WritePlan, append_section, fill_for

SECTION = "Opened by agentic-dev run `x`.\n\nAgentic-Run: x"


def pr_plan(section: str | None) -> WritePlan:
    return WritePlan(
        tool="github.openPR",
        action="open_pr",
        summary="Open a pull request",
        target=PlanTarget(kind="repo", label="acme/hello", url=None),
        fields={"provenance": section},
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

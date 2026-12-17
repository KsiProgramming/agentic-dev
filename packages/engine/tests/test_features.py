# ruff: noqa: E501
"""The long-running build (13.10): a features loop's spec rules, the engine's grading of each pass
and the runs of the "Long-running build" template on the fake runtime. Tests assert what each
pass's coder *receives* (lessons, rule 1) and that nothing an agent says changes a feature."""

import asyncio
import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import JsonValue

from agentic_engine.agent import RunContext
from agentic_engine.artifacts import InMemoryArtifactStore
from agentic_engine.events import InMemoryEventSink, RunEvent
from agentic_engine.evidence import TestCases
from agentic_engine.features import (
    ALL_PASS,
    FeatureList,
    Progress,
    append_progress,
    as_list,
    grade,
    parse_features,
    start,
)
from agentic_engine.gate import FileChange, FileEdit, GateDecision
from agentic_engine.graph import checkpoint_serde, resume_workflow, run_workflow
from agentic_engine.integrate import (
    BranchIntegrator,
    Integration,
    MergeRequest,
    StartedBranch,
)
from agentic_engine.policy import PLATFORM_POLICY, with_budget
from agentic_engine.spec import WorkflowSpec, validate_workflow
from agentic_engine.templates import LongBuildParams, build_long_build_spec, get_template
from agentic_runtime import AgentRequest, AgentRun, Message, ToolDefinition, ToolOutput, Usage
from agentic_runtime.fake import Delay, FakeRuntime
from agentic_runtime.testing import is_plan_call, plan_answer

PR_URL = "https://github.com/acme/shop/pull/3"
NODE_NOTE = "per-test results need a test script that runs jest, vitest or node --test"


# --- helpers ------------------------------------------------------------------------------------


def listing(n: int) -> FeatureList:
    return FeatureList.model_validate(
        {
            "init_script": "set -eu\ndotnet build --no-restore",
            "features": [
                {
                    "id": f"F-{i:03d}",
                    "title": f"Feature {i}",
                    "description": f"Build the feature number {i}.",
                    "tests": [f"tests.test_app::test_f_{i:03d}_works"],
                }
                for i in range(1, n + 1)
            ],
        }
    )


def dump(spec: WorkflowSpec) -> dict[str, Any]:
    return spec.model_dump(mode="json", by_alias=True, exclude_none=True)


def issues(raw: dict[str, Any], policy: Any = PLATFORM_POLICY) -> list[tuple[str, str]]:
    found = validate_workflow(raw, policy=policy, priced=lambda _: True, default_model="default")
    return [(i.code, i.path) for i in found]


def nodes(raw: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "id" in node and "type" in node:
                found[node["id"]] = node
            for value in node.values():  # type: ignore[reportUnknownVariableType]
                walk(value)
        elif isinstance(node, list):
            for item in node:  # type: ignore[reportUnknownVariableType]
                walk(item)

    walk(raw["root"])
    return found


def case(feature: int, status: str, name: str | None = None) -> tuple[str, str, tuple[str, ...]]:
    fid = f"F-{feature:03d}"
    return (name or f"tests.test_app::test_f_{feature:03d}_works", status, (fid,))


def cases(*items: tuple[str, str, tuple[str, ...]]) -> TestCases:
    return TestCases(cases=list(items), ran=True)


# --- spec and validation ------------------------------------------------------------------------


def template_dump(**kw: Any) -> dict[str, Any]:
    return dump(build_long_build_spec(LongBuildParams(**kw)))


def test_the_template_validates_and_is_in_the_gallery() -> None:
    assert issues(template_dump()) == []
    assert issues(template_dump(from_spec_file=True)) == []
    template = get_template("long-build")
    assert template is not None and template.requires == ("claude", "github")


def test_a_features_loop_may_have_more_passes_than_a_loop_up_to_feature_passes() -> None:
    raw = template_dump(max_passes=100)

    assert nodes(raw)["build"]["max_iterations"] == 100
    assert issues(raw) == []


def test_a_features_loop_above_the_platform_cap_fails() -> None:
    raw = template_dump()
    nodes(raw)["build"]["max_iterations"] = 101

    assert ("features_cap_exceeded", "root.steps[1].max_iterations") in issues(raw)


def test_a_features_loop_above_the_workspace_limit_is_a_policy_issue() -> None:
    lowered = PLATFORM_POLICY.model_copy(update={"feature_passes": 5})
    found = validate_workflow(
        template_dump(max_passes=6),
        policy=lowered,
        priced=lambda _: True,
        default_model="default",
    )

    [issue] = [i for i in found if i.code == "policy_limit"]
    assert (issue.limit, issue.value, issue.observed) == ("feature_passes", 5, 6)


def test_a_loop_without_features_is_still_held_to_five_passes_and_needs_until() -> None:
    from agentic_engine.spec import parse_spec

    agent = {"type": "agent", "id": "a", "role": "R", "instructions": "Go."}
    base = {"spec_version": "0", "id": "x", "name": "X"}
    with pytest.raises(ValueError, match="at most 5"):
        parse_spec(
            {
                **base,
                "root": {
                    "type": "loop",
                    "id": "l",
                    "body": agent,
                    "until": "true",
                    "max_iterations": 6,
                },
            }
        )
    with pytest.raises(ValueError, match="`until` is required"):
        parse_spec(
            {**base, "root": {"type": "loop", "id": "l", "body": agent, "max_iterations": 2}}
        )


def test_a_coder_that_does_not_start_from_the_initializer_fails() -> None:
    raw = template_dump()
    del nodes(raw)["coder"]["start_from"]

    found = issues(raw)

    assert any(code == "features_without_frozen_tests" for code, _ in found)


def test_a_node_in_the_body_that_writes_the_features_artifact_is_refused() -> None:
    raw = template_dump()
    nodes(raw)["coder"]["writes"] = "features.json"

    assert any(code == "features_invalid" for code, _ in issues(raw))


def test_a_malformed_features_block_fails() -> None:
    raw = template_dump()
    nodes(raw)["build"]["features"]["node"] = "nobody"

    assert ("features_invalid", "root.steps[1].features.node") in issues(raw)

    raw = template_dump()
    nodes(raw)["build"]["features"]["smoke"] = "../init.sh"
    assert any(code == "schema" for code, _ in issues(raw))


def test_the_initializer_must_write_the_features_artifact() -> None:
    raw = template_dump()
    del nodes(raw)["initializer"]["writes"]

    assert any(code == "features_invalid" for code, _ in issues(raw))


def test_the_feature_list_schema_takes_the_documented_shape() -> None:
    assert parse_features(listing(2).model_dump_json()) is not None
    assert (
        parse_features(
            '{"features": [{"id": "F-1", "title": "t", "description": "d", "tests": ["x"]}]}'
        )
        is None
    )
    assert parse_features('{"features": []}') is None
    same = listing(1).model_dump(mode="json")
    same["features"].append(same["features"][0])
    assert parse_features(json.dumps(same)) is None


# --- grading: the state machine -----------------------------------------------------------------


def graded(n: int = 3, **baseline: str) -> Progress:
    """Progress after a baseline in which every test fails."""
    first = start("build", listing(n))
    return grade(
        first,
        cases=cases(*[case(i, "failed") for i in range(1, n + 1)]),
        error=None,
        smoke=None,
        pass_number=0,
        max_attempts=3,
        baseline=True,
    )


def step(
    progress: Progress, *items: tuple[str, str, tuple[str, ...]], n: int, attempts: int = 3
) -> Progress:
    return grade(
        progress,
        cases=cases(*items),
        error=None,
        smoke={"status": "passed"},
        pass_number=n,
        max_attempts=attempts,
    )


def states(progress: Progress) -> dict[str, str]:
    return {f.id: f.state for f in progress.features}


def test_the_baseline_names_the_first_feature_and_counts_no_attempt() -> None:
    progress = graded()

    assert progress.named == "F-001"
    assert progress.baseline == {c: "failed" for c in progress.baseline}
    assert all(f.attempts == 0 for f in progress.features)
    assert progress.passing == 0


def test_a_feature_passes_when_its_test_passes_and_the_next_is_named() -> None:
    progress = step(graded(), case(1, "passed"), case(2, "failed"), case(3, "failed"), n=1)

    assert states(progress) == {"F-001": "passing", "F-002": "failing", "F-003": "failing"}
    assert progress.named == "F-002"
    assert progress.features[0].first_passed_at_pass == 1


def test_a_test_that_already_passed_at_the_baseline_does_not_prove_its_feature() -> None:
    first = start("build", listing(1))
    baseline = grade(
        first,
        cases=cases(case(1, "passed")),
        error=None,
        smoke=None,
        pass_number=0,
        max_attempts=3,
        baseline=True,
    )

    progress = step(baseline, case(1, "passed"), n=1)

    assert states(progress) == {"F-001": "failing"}


def test_a_new_test_in_a_changed_name_is_not_proof_when_another_linked_test_fails() -> None:
    progress = step(
        graded(1), case(1, "passed"), case(1, "failed", "tests.test_app::test_f_001_edge"), n=1
    )

    assert states(progress) == {"F-001": "failing"}


def test_a_feature_that_passed_and_fails_again_is_regressed_and_named_first() -> None:
    one = step(graded(), case(1, "passed"), case(2, "failed"), case(3, "failed"), n=1)

    two = step(one, case(1, "failed"), case(2, "passed"), case(3, "failed"), n=2)

    assert states(two) == {"F-001": "regressed", "F-002": "passing", "F-003": "failing"}
    assert two.named == "F-001"
    assert as_list(listing(3), two).features[0].passes is False
    assert as_list(listing(3), two).features[1].passes is True
    assert two.features[0].first_passed_at_pass == 1  # kept: it first passed at pass 1


def test_after_max_attempts_a_feature_is_stuck_and_the_next_is_named() -> None:
    failing = (case(1, "failed"), case(2, "failed"), case(3, "failed"))
    progress = step(graded(), *failing, n=1, attempts=2)
    assert states(progress)["F-001"] == "failing"  # one attempt of two
    assert progress.named == "F-001"

    progress = step(progress, *failing, n=2, attempts=2)

    assert states(progress)["F-001"] == "stuck"
    assert progress.named == "F-002"
    assert progress.features[0].attempts == 2


def test_the_loop_ends_when_every_remaining_feature_is_stuck_or_unchecked() -> None:
    progress = graded(1)
    for n in (1, 2):
        progress = step(progress, case(1, "failed"), n=n, attempts=2)

    assert progress.ended == "no feature is left to build"
    assert progress.named is None


def test_every_feature_passing_ends_the_loop() -> None:
    progress = step(graded(2), case(1, "passed"), case(2, "passed"), n=1)

    assert progress.ended == ALL_PASS


def test_a_node_module_reads_not_checked_with_its_reason() -> None:
    first = start("build", listing(2))

    progress = grade(
        first,
        cases=TestCases(cases=[], blind=NODE_NOTE, ran=True),
        error=None,
        smoke=None,
        pass_number=0,
        max_attempts=3,
        baseline=True,
    )

    assert states(progress) == {"F-001": "not_checked", "F-002": "not_checked"}
    assert {f.reason for f in progress.features} == {NODE_NOTE}
    assert progress.named is None  # nothing the loop can build or grade


def test_tests_that_could_not_run_change_no_state() -> None:
    one = step(graded(2), case(1, "passed"), case(2, "failed"), n=1)

    two = grade(
        one, cases=None, error="test run timed out", smoke=None, pass_number=2, max_attempts=3
    )

    assert states(two) == states(one)
    assert two.error == "test run timed out"
    assert two.smoke == one.smoke  # an absent smoke keeps the last


def test_a_smoke_result_is_kept_for_the_next_pass() -> None:
    smoke: dict[str, JsonValue] = {
        "status": "failed",
        "reason": "smoke failed (exit 1)",
        "output_tail": "boom",
    }

    progress = grade(
        graded(),
        cases=cases(case(1, "failed")),
        error=None,
        smoke=smoke,
        pass_number=1,
        max_attempts=3,
    )

    assert progress.smoke == smoke


def test_progress_md_keeps_the_newest_passes_within_its_cap() -> None:
    text = ""
    for n in range(1, 60):
        text = append_progress(text, f"## Pass {n}\n\n" + "x" * 900 + "\n")

    assert len(text) <= 20_000
    assert "## Pass 59" in text and "## Pass 1\n" not in text


# --- the runs -----------------------------------------------------------------------------------


class World:
    """The repository as the tools see it: which features' tests pass on the coder's branch."""

    def __init__(self, n: int) -> None:
        self.features = listing(n)
        self.done: set[int] = set()
        self.lazy: set[int] = set()  # features the coder never gets right
        self.weak: set[int] = set()  # features whose test already passes on the initializer's tree
        self.smoke: list[dict[str, JsonValue]] = []
        self.test_runs: list[dict[str, JsonValue]] = []
        self.prs: list[dict[str, JsonValue]] = []

    def report(self, node: str, select: Sequence[str]) -> dict[str, JsonValue]:
        cases_: list[JsonValue] = []
        for fid in select:
            i = int(fid.split("-")[1])
            if node == "initializer":
                status = "passed" if i in self.weak else "failed"
            else:
                status = "passed" if (i in self.done or i in self.weak) else "failed"
            cases_.append(
                {
                    "name": f"tests.test_app::test_f_{i:03d}_works",
                    "file": "tests/test_app.py",
                    "status": status,
                    "ids": [fid],
                }
            )
        module: dict[str, JsonValue] = {
            "path": ".",
            "ecosystem": "python",
            "runner": "pytest",
            "status": "passed",
            "build": "ran",
            "passed": 1,
            "failed": 0,
            "skipped": 0,
            "failures": [],
            "cases": cases_,
        }
        return {"tool": "build.test", "checks": [module], "truncated": False}


class Tools:
    """`build.test`, `build.smoke` and GitHub, answering from the `World`."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.calls: list[tuple[str, dict[str, JsonValue], str | None]] = []

    def definitions(self) -> Sequence[ToolDefinition]:
        return [ToolDefinition(name="github.openPR")]

    async def call(
        self, name: str, arguments: dict[str, JsonValue], *, node_id: str | None = None
    ) -> ToolOutput:
        if is_plan_call(arguments):
            return plan_answer(name, arguments)
        self.calls.append((name, arguments, node_id))
        if name == "build.test":
            self.world.test_runs.append(arguments)
            select = [str(s) for s in arguments.get("select") or []]  # type: ignore[union-attr]
            return ToolOutput(text="tests", data=self.world.report(str(arguments["node"]), select))
        if name == "build.smoke":
            result: dict[str, JsonValue] = {
                "tool": "build.smoke",
                "script": str(arguments.get("script")),
                "status": "passed",
                "exit_code": 0,
                "reason": None,
                "output_tail": "",
            }
            self.world.smoke.append(result)
            return ToolOutput(text="smoke", data=result)
        self.world.prs.append(arguments)
        return ToolOutput(text=PR_URL, data={"url": PR_URL, "number": 3})


class Branches(BranchIntegrator):
    """The sandbox as a fake: which writers started from which, and each writer's commit log."""

    def __init__(self) -> None:
        self.started: list[tuple[str, str]] = []
        self.commits: list[str] = []

    async def integrate(self, orchestrator_id: str, sources: Sequence[MergeRequest]) -> Integration:
        return Integration(branch="agent/x", head="1" * 40)

    async def start_tasks(self, orchestrator_id: str, keys: Sequence[str]) -> None:
        pass

    async def start_writer(
        self, node_id: str, source: str, *, orchestrator: bool = False
    ) -> StartedBranch:
        self.started.append((node_id, source))
        return StartedBranch(start="a" * 40, files=["init.sh", "tests/test_app.py"])

    async def log(self, node_id: str, limit: int) -> list[str]:
        return self.commits[:limit]


class Changes:
    async def changes(self, ran: Sequence[str]) -> list[FileChange]:
        return [FileChange(node_id="coder", path="a.py", status="added", editable=True, after="x")]

    async def apply(self, gate_id: str, edits: Sequence[FileEdit]) -> dict[str, str]:
        return {"coder": "abc"}

    async def commit(self, edits: Sequence[FileEdit], message: str) -> dict[str, str]:
        return {"coder": "abc"}


class Agents:
    """The initializer answers the feature list; each coder builds the feature it was named (or
    says it did, for the `claims` it makes without building anything)."""

    def __init__(
        self, world: World, branches: Branches, *, claim: str | None = None, cost: float = 0.0001
    ) -> None:
        self.world = world
        self.branches = branches
        self.claim = claim
        self.cost = cost
        self.requests: list[AgentRequest] = []
        self.initializer_answers: list[str] = []
        self.hang_on_pass: int | None = None
        self.heal_on: int | None = None  # the initializer's n-th answer fixes the weak tests

    def start(self, request: AgentRequest) -> AgentRun:
        self.requests.append(request)
        usage = Usage(model="fake", input_tokens=10, output_tokens=10, estimated_usd=self.cost)
        if request.node_id == "initializer":
            asked = len([r for r in self.requests if r.node_id == "initializer"])
            if self.heal_on == asked:
                self.world.weak = set()
            answer = (
                self.initializer_answers.pop(0)
                if self.initializer_answers
                else self.world.features.model_dump_json()
            )
            return FakeRuntime({"initializer": [Message(text=answer), usage]}).start(request)
        coders = [r for r in self.requests if r.node_id == "coder"]
        if self.hang_on_pass == len(coders):
            return FakeRuntime({"coder": [Delay(60), usage]}).start(request)
        named = _named(request.input)
        if named is not None and (named not in self.world.lazy) and self.claim is None:
            self.world.done.add(named)
            self.branches.commits.insert(0, f"abc{named:04d} Build feature {named}")
        text = self.claim or f"Built feature {named}."
        return FakeRuntime({"coder": [Message(text=text), usage]}).start(request)


def _named(text: str) -> int | None:
    marker = "## Feature to build\n**F-"
    at = text.find(marker)
    return int(text[at + len(marker) : at + len(marker) + 3]) if at >= 0 else None


class Run:
    def __init__(
        self,
        n: int = 3,
        *,
        claim: str | None = None,
        cost: float = 0.0001,
        budget: str | None = None,
        **params: Any,
    ) -> None:
        self.world = World(n)
        self.branches = Branches()
        self.agents = Agents(self.world, self.branches, claim=claim, cost=cost)
        self.tools = Tools(self.world)
        self.spec = build_long_build_spec(LongBuildParams(**params))
        self.sink = InMemoryEventSink()
        self.artifacts = InMemoryArtifactStore()
        policy = with_budget(PLATFORM_POLICY, Decimal(budget)) if budget else PLATFORM_POLICY
        self.common: dict[str, Any] = {
            "run_id": uuid4(),
            "sink": self.sink,
            "checkpointer": InMemorySaver(serde=checkpoint_serde()),
            "tools": self.tools,
            "review": Changes(),
            "artifacts": self.artifacts,
            "integrator": self.branches,
            "context": RunContext(repo="acme/shop", request="Build a todo app."),
            "policy": policy,
        }
        self.attempt = 1

    async def start(self) -> Any:
        return await run_workflow(self.spec, self.agents, "Build a todo app.", **self.common)

    async def approve(self) -> Any:
        self.attempt += 1
        return await resume_workflow(
            self.spec, self.agents, "Build a todo app.",
            next_seq=self.sink.events[-1].seq + 1, attempt=self.attempt,
            decision=GateDecision(decision="approve"), **self.common,
        )  # fmt: skip

    async def to_pr_gate(self) -> Any:
        first = await self.start()
        assert first.status == "waiting"
        return await self.approve()

    def of(self, type: str, node: str | None = None) -> list[RunEvent]:
        return [
            e for e in self.sink.events if e.type == type and (node is None or e.node_id == node)
        ]

    def coders(self) -> list[AgentRequest]:
        return [r for r in self.agents.requests if r.node_id == "coder"]


async def test_a_ten_feature_build_runs_until_every_feature_passes() -> None:
    run = Run(10)

    result = await run.to_pr_gate()

    assert result.status == "waiting"  # the pull request gate
    checks = run.of("features_checked", "build")
    assert [e.payload["pass"] for e in checks] == list(range(0, 11))  # the baseline, then 10 passes
    assert [e.payload["passing"] for e in checks] == list(range(0, 11))
    assert checks[0].payload["smoke"] is None
    assert all(e.payload["smoke"]["status"] == "passed" for e in checks[1:])  # type: ignore[index]
    end = run.of("node_completed", "build")[-1]
    assert (end.payload["stop_reason"], end.payload["passing"], end.payload["total"]) == (
        "all_features_pass",
        10,
        10,
    )
    assert len(run.coders()) == 10
    final = await run.approve()
    assert final.status == "completed"
    assert [a["from_node"] for a in run.world.prs] == ["coder"]


async def test_the_engine_writes_the_features_and_progress_artifacts_after_each_pass() -> None:
    run = Run(3)
    await run.to_pr_gate()

    latest = await run.artifacts.get("features.json", None)
    final = FeatureList.model_validate_json(latest.content)  # type: ignore[union-attr]
    assert [f.passes for f in final.features] == [True, True, True]
    notes = (await run.artifacts.get("progress.md", None)).content  # type: ignore[union-attr]
    assert notes.count("## Pass ") == 3 and "Worked on: F-002" in notes
    assert "3 of 3 features pass" in notes


async def test_each_pass_gets_one_named_feature_the_list_the_progress_the_log_and_the_smoke() -> (
    None
):
    run = Run(3)
    await run.to_pr_gate()

    first, second, third = run.coders()[:3]
    assert first.input.startswith("This is one pass of a build graded feature by feature.")
    assert "## Feature to build\n**F-001: Feature 1**" in first.input
    assert "Build the feature number 1." in first.input
    assert "`tests.test_app::test_f_001_works`" in first.input
    assert "| F-001 | failing | Feature 1 |" in first.input
    assert "No pass has run yet." in first.input and "No commits yet." in first.input
    assert "`init.sh` has not run yet." in first.input
    # The second pass knows what the first did, from the engine's records and not from a chat.
    assert "## Feature to build\n**F-002: Feature 2**" in second.input
    assert "| F-001 | passing | Feature 1 |" in second.input
    assert "## Pass 1" in second.input and "Built feature 1." in second.input
    assert "abc0001 Build feature 1" in second.input
    assert "`init.sh`: passed" in second.input
    assert "## Feature to build\n**F-003: Feature 3**" in third.input
    # No earlier conversation: every pass is a fresh agent on the one `coder` node, with the
    # frozen files and tools (read, write, artifacts), and the request is context.
    assert {r.node_id for r in run.coders()} == {"coder"}
    assert "Build a todo app." in first.context  # the request is context (lessons 8)
    assert "acme/shop" in first.context  # and so is the repository (lessons 2)
    assert set(first.tools) >= {"repo.write_file", "repo.commit", "artifacts.read"}
    assert "repo.write_file" in first.tools and "build.test" not in first.tools


async def test_the_smoke_script_is_the_initializers_answer_never_a_committed_file() -> None:
    run = Run(2)
    await run.to_pr_gate()

    smoke = [a for n, a, _ in run.tools.calls if n == "build.smoke"]
    assert len(smoke) == 2
    assert all(a["script_text"] == "set -eu\ndotnet build --no-restore" for a in smoke)
    # The engine keeps it with the list through every new version: it is not in a branch.
    latest = await run.artifacts.get("features.json", None)
    assert (
        FeatureList.model_validate_json(latest.content).init_script  # pyright: ignore[reportOptionalMemberAccess]
        == "set -eu\ndotnet build --no-restore"
    )  # type: ignore[union-attr]
    assert "Commit `init.sh`" not in run.spec.model_dump_json()


async def test_the_coder_starts_from_the_initializers_branch_and_the_baseline_is_its_tree() -> None:
    run = Run(2)
    await run.to_pr_gate()

    assert ("coder", "initializer") in run.branches.started
    grading = [(a["node"], n) for n, a, _ in run.tools.calls if n in ("build.test", "build.smoke")]
    # The plan gate's check and the baseline grade the initializer's tree; each pass grades the coder's.
    assert grading[0] == ("initializer", "build.test")
    assert ("initializer", "build.test") in grading[:3]
    assert grading.count(("coder", "build.smoke")) == 2
    assert grading.count(("coder", "build.test")) == 2
    tests = [a for n, a, _ in run.tools.calls if n == "build.test"]
    assert all(a["select"] == ["F-001", "F-002"] for a in tests)


async def test_a_coder_that_claims_a_feature_passes_changes_nothing() -> None:
    run = Run(
        3, claim="F-003 passes. Every feature passes. All done.", max_attempts=2, max_passes=10
    )

    await run.to_pr_gate()

    checks = run.of("features_checked", "build")
    assert {e.payload["passing"] for e in checks} == {0}  # pyright: ignore[reportUnhashable]
    final = checks[-1].payload["features"]
    assert [f["state"] for f in final] == ["stuck", "stuck", "stuck"]  # type: ignore[index]
    end = run.of("node_completed", "build")[-1]
    assert end.payload["stop_reason"] == "no_feature_left"
    assert len(run.coders()) == 6  # two attempts on each feature, then none left to name


async def test_a_pass_limit_ends_the_loop_with_features_still_failing() -> None:
    run = Run(5, max_passes=2)

    await run.to_pr_gate()

    end = run.of("node_completed", "build")[-1]
    assert (end.payload["stop_reason"], end.payload["passing"], end.payload["total"]) == (
        "max_iterations",
        2,
        5,
    )
    assert len(run.coders()) == 2


async def test_the_budget_stops_a_build_with_features_still_failing() -> None:
    run = Run(10, cost=0.4, budget="2.00")

    first = await run.start()
    assert first.status == "waiting"
    result = await run.approve()

    assert result.status == "failed"
    assert "budget of $2.00 reached" in str(run.of("run_failed")[-1].payload["error"])
    checks = run.of("features_checked", "build")
    assert 0 < len(run.coders()) < 10
    assert checks[-1].payload["passing"] < 10  # pyright: ignore[reportOperatorIssue]
    assert [e.payload["limit"] for e in run.of("policy_limit_exceeded")] == ["budget_usd"]


async def test_an_initializer_whose_feature_has_no_failing_test_is_sent_back_without_a_person() -> (
    None
):
    run = Run(3)
    run.world.weak = {2}  # F-002's test already passes on the initializer's tree
    run.agents.heal_on = 2

    first = await run.start()

    # The check sent it back (no pause), the initializer wrote again, then the plan gate waited.
    assert first.status == "waiting"
    sent = [
        e for e in run.of("gate_decided", "approve_plan") if e.payload.get("source") == "checks"
    ]
    assert len(sent) == 1
    assert len([r for r in run.agents.requests if r.node_id == "initializer"]) == 2
    retry = [r for r in run.agents.requests if r.node_id == "initializer"][1]
    assert "## Features" in retry.input and "F-002: a test of it already passes" in retry.input


async def test_the_plan_check_never_sends_the_initializer_back_on_the_loops_last_pass() -> None:
    run = Run(2, plan_passes=2)
    run.world.weak = {1}  # never fixed

    first = await run.start()

    assert first.status == "waiting"  # pass 2 is the last: a person sees the failing pack
    assert len([r for r in run.agents.requests if r.node_id == "initializer"]) == 2
    pack = run.of("evidence_collected", "approve_plan")[-1].payload
    assert pack["rounds_left"] == 0
    assert [c["status"] for c in pack["checks"]] == ["failed"]  # type: ignore[index]


async def test_the_baseline_shows_every_feature_failing_before_the_first_coder() -> None:
    run = Run(3)
    await run.to_pr_gate()

    baseline = run.of("features_checked", "build")[0].payload
    assert baseline["pass"] == 0
    assert [f["state"] for f in baseline["features"]] == ["failing"] * 3  # type: ignore[index]
    order = [e.type for e in run.sink.events if e.node_id in ("coder", "build")]
    assert order.index("features_checked") < order.index(
        "node_started", order.index("loop_iteration_started")
    )


async def test_a_worker_killed_mid_loop_resumes_with_the_feature_state_intact() -> None:
    run = Run(4)
    run.agents.hang_on_pass = 3
    await run.start()  # waiting at the plan gate
    run.attempt += 1
    task = asyncio.create_task(
        resume_workflow(
            run.spec,
            run.agents,
            "Build a todo app.",
            next_seq=run.sink.events[-1].seq + 1,
            attempt=run.attempt,
            decision=GateDecision(decision="approve"),
            **run.common,
        )
    )
    for _ in range(500):
        await asyncio.sleep(0.01)
        if len(run.coders()) == 3:
            break
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [e.payload["passing"] for e in run.of("features_checked", "build")] == [0, 1, 2]

    run.agents.hang_on_pass = None
    run.attempt += 1
    result = await resume_workflow(
        run.spec, run.agents, "Build a todo app.",
        next_seq=run.sink.events[-1].seq + 1, attempt=run.attempt, **run.common,
    )  # fmt: skip

    assert result.status == "waiting"  # the pull request gate
    assert [e.payload["passing"] for e in run.of("features_checked", "build")] == [0, 1, 2, 3, 4]
    resumed = [r for r in run.coders()][3]
    assert "| F-001 | passing |" in resumed.input and "| F-002 | passing |" in resumed.input
    assert (
        "## Feature to build\n**F-003:" in resumed.input
    )  # the pass that was cut off is run again
    assert run.of("node_completed", "build")[-1].payload["stop_reason"] == "all_features_pass"


async def test_the_circuit_breakers_and_the_trifecta_check_accept_the_features_loop() -> None:
    # 13.9: a spec-file build reads private, untrusted data and publishes, behind a gate.
    assert issues(template_dump(from_spec_file=True)) == []
    # 13.7: the verify step is the engine's own, so a breaker has no step of its own to watch
    # in it; the coder's steps are watched as any agent's.
    run = Run(2)
    await run.to_pr_gate()
    assert run.of("breaker_tripped") == []

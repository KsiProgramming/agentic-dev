"""The run record's hidden step (14.5, group 3): planned at the pull request's gate as an optional
item, or at its own `run_record.gate` in a report-only run; pushed only when approved; a refused
push, a rejection and an expiry all end the run `completed`.

The tools are a fake world that plans and pushes the way `agentic_tools.github` does (its own tests
run the real server on a local bare repo). The record it pushes is built, like the worker's source,
from what the run has logged by then, so the test sees whether the pull request is in it."""

import asyncio
import json
from collections.abc import Sequence
from typing import Any, cast
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import JsonValue

from agentic_engine.agent import RunContext
from agentic_engine.artifacts import InMemoryArtifactStore
from agentic_engine.events import InMemoryEventSink
from agentic_engine.gate import FileChange, FileEdit, GateDecision
from agentic_engine.graph import checkpoint_serde, resume_workflow, run_workflow
from agentic_engine.graph.record_step import record_planned_by, with_run_record
from agentic_engine.run_record import RECORD_GATE, RECORD_GATE_TITLE, RECORD_STEP
from agentic_engine.spec import GateNode, Node, SequenceNode, WorkflowSpec, parse_spec
from agentic_runtime import Message, ToolDefinition, ToolOutput
from agentic_runtime.fake import ECHO_USAGE, FakeRuntime
from agentic_runtime.plans import PlanTarget, WritePlan, append_section
from agentic_runtime.testing import is_plan_call

PR = "https://github.com/acme/shop/pull/9"
BRANCH = "agentic/runs/v1"


class World:
    """GitHub as a fake executor: a writer's branch with a tip and the nodes its commits carry,
    and the record branch with the run folders on it. `openPR` adds a provenance section listing
    the nodes (and the record's path when the engine says it is planned at the same gate)."""

    def __init__(self, sink: InMemoryEventSink) -> None:
        self.sink = sink
        self.tip = "a" * 40
        self.nodes = ["writer"]
        self.recorded: dict[str, str] = {}  # run folder -> summary
        self.pushes = 0
        self.refuse: str | None = None
        self.die_after_push = False
        self.pushed = asyncio.Event()
        self.calls: list[tuple[str, dict[str, JsonValue], str | None]] = []
        self.plan_calls: list[tuple[str, dict[str, JsonValue]]] = []

    def definitions(self) -> Sequence[ToolDefinition]:
        return [ToolDefinition(name="github.openPR"), ToolDefinition(name="github.pushRunRecord")]

    def _section(self, record: bool) -> str:
        lines = "\n".join(f"Agentic-Node: {n}" for n in self.nodes)
        line = "Opened by agentic-dev run `x`."
        if record:
            line += f"\n\nIts run record: `runs/x/` on the `{BRANCH}` branch, pushed if approved."
        return f"{line}\n\nAgentic-Run: x\n{lines}"

    def _summary(self) -> str:
        """The record so far, as the worker's source builds it from the run's events."""
        opened = [e for e in self.sink.events if e.type == "pr_opened"]
        url = (opened[-1].payload or {}).get("url") if opened else None
        return f"# Run x\n\n- Pull request: `{url or 'not yet'}`\n"

    async def call(
        self, name: str, arguments: dict[str, JsonValue], *, node_id: str | None = None
    ) -> ToolOutput:
        if is_plan_call(arguments):
            self.plan_calls.append((name, arguments))
        else:
            self.calls.append((name, arguments, node_id))
        if name == "github.openPR":
            return self._pr(arguments)
        return await self._record(arguments)

    def _pr(self, arguments: dict[str, JsonValue]) -> ToolOutput:
        section = self._section(arguments.get("record") is True)
        body = append_section(str(arguments.get("body", "")), section)
        fields: dict[str, JsonValue] = {
            "repo": "acme/shop",
            "head": "agent/x/writer",
            "base": "main",
            "commit": self.tip,
            "commits": 1,
            "title": arguments["title"],
            "body": body,
            "provenance": section,
        }
        if is_plan_call(arguments):
            plan = WritePlan(
                tool="github.openPR",
                action="open_pr",
                summary="Open",
                target=PlanTarget(kind="repo", label="acme/shop"),
                fields=fields,
                body=body,
                expect={"tip": self.tip},
            )
            return ToolOutput(text=plan.summary, data=plan.model_dump(mode="json"))
        expect = arguments.get("expect")
        if isinstance(expect, dict) and expect.get("tip") != self.tip:
            return ToolOutput(text="plan_stale: the branch moved", is_error=True)
        data = {k: v for k, v in fields.items() if k != "commits"} | {"url": PR, "number": 9}
        return ToolOutput(text=json.dumps(data), data=data)

    async def _record(self, arguments: dict[str, JsonValue]) -> ToolOutput:
        folder = "runs/x/"
        if is_plan_call(arguments):
            plan = WritePlan(
                tool="github.pushRunRecord",
                action="push_record",
                summary=f"Push the run record to {folder} on {BRANCH}",
                target=PlanTarget(kind="repo", label="acme/shop"),
                fields={
                    "repo": "acme/shop",
                    "branch": BRANCH,
                    "path": folder,
                    "include_prompts": False,
                    "public": False,
                },
                body=self._summary(),
            )
            return ToolOutput(text=plan.summary, data=plan.model_dump(mode="json"))
        if self.refuse is not None:
            return ToolOutput(
                text=f"Error executing tool pushRunRecord: {self.refuse}: GitHub refused it",
                is_error=True,
            )
        already = folder in self.recorded
        if not already:
            self.pushes += 1
            self.recorded[folder] = self._summary()
        if self.die_after_push:  # the worker dies before the step is checkpointed
            self.die_after_push = False
            self.pushed.set()
            await asyncio.sleep(60)
        data: dict[str, JsonValue] = {
            "branch": BRANCH,
            "path": folder,
            "commit": "c" * 40,
            "url": f"https://github.com/acme/shop/blob/{'c' * 40}/runs/x/summary.md",
            "repo": "acme/shop",
            "already_recorded": already,
        }
        return ToolOutput(text=json.dumps(data), data=data)


class Review:
    """The writer's branch as a gate shows it; an edit moves the tip and adds the gate's node to
    the branch's commits, as the real commit does (14.1)."""

    def __init__(self, world: World) -> None:
        self.world = world

    async def changes(self, ran: Sequence[str]) -> list[FileChange]:
        return [
            FileChange(node_id="writer", path="NOTES.md", status="added", editable=True, after="x")
        ]

    async def apply(self, gate_id: str, edits: Sequence[FileEdit]) -> dict[str, str]:
        self.world.tip = "b" * 40
        self.world.nodes.append(gate_id)
        return {"writer": self.world.tip}

    async def commit(self, edits: Sequence[FileEdit], message: str) -> dict[str, str]:
        return await self.apply(message, edits)


WRITER: dict[str, Any] = {
    "type": "agent",
    "id": "writer",
    "role": "W",
    "instructions": "Write.",
    "tools": ["repo.write_file", "repo.commit"],
}
SCAN: dict[str, Any] = {"type": "agent", "id": "scan", "role": "S", "instructions": "Scan."}
GATE: dict[str, Any] = {"type": "gate", "id": "gate", "title": "Publish?"}
PUBLISH: dict[str, Any] = {
    "type": "tool",
    "id": "publish",
    "tool": "github.openPR",
    "args": {"from_node": "writer", "title": "Add notes", "body": "Notes."},
}


def spec(*steps: dict[str, Any]) -> WorkflowSpec:
    return parse_spec(
        {
            "spec_version": "0",
            "id": "w",
            "name": "W",
            "root": {"type": "sequence", "id": "main", "steps": list(steps)},
        }
    )


class Run:
    def __init__(self, workflow: WorkflowSpec) -> None:
        self.spec = workflow
        self.sink = InMemoryEventSink()
        self.world = World(self.sink)
        self.runtime = FakeRuntime(
            {
                "writer": [Message(text="done"), ECHO_USAGE],
                "scan": [Message(text="report"), ECHO_USAGE],
            }
        )
        self.run_id = uuid4()
        self.checkpointer = InMemorySaver(serde=checkpoint_serde())
        self.attempt = 1
        self.common: dict[str, Any] = {
            "run_id": self.run_id,
            "sink": self.sink,
            "checkpointer": self.checkpointer,
            "tools": self.world,
            "review": Review(self.world),
            "artifacts": InMemoryArtifactStore(),
            "context": RunContext(request="go"),
            "run_record": True,
        }

    async def start(self) -> Any:
        return await run_workflow(self.spec, self.runtime, "go", **self.common)

    async def decide(self, decision: GateDecision | None = None) -> Any:
        self.attempt += 1
        return await resume_workflow(
            self.spec,
            self.runtime,
            "go",
            next_seq=self.sink.events[-1].seq + 1,
            attempt=self.attempt,
            decision=decision,
            **self.common,
        )

    def plans(self) -> list[dict[str, Any]]:
        waiting = [e for e in self.sink.events if e.type == "gate_waiting"][-1]
        return cast(list[dict[str, Any]], (waiting.payload or {})["plans"])

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [dict(e.payload or {}) for e in self.sink.events if e.type == kind]

    def checked(self) -> list[tuple[str | None, str]]:
        return [
            (e.node_id, str((e.payload or {})["outcome"]))
            for e in self.sink.events
            if e.type == "write_checked"
        ]

    def record_pushes(self) -> list[dict[str, JsonValue]]:
        return [a for n, a, _ in self.world.calls if n == "github.pushRunRecord"]


# --- where the record step goes -----------------------------------------------------------------


def steps_of(workflow: WorkflowSpec) -> list[Node]:
    assert isinstance(workflow.root, SequenceNode)
    return list(workflow.root.steps)


def test_a_run_with_a_pr_gate_gets_only_the_step_planned_by_that_gate() -> None:
    found = with_run_record(spec(WRITER, GATE, PUBLISH))

    assert [s.id for s in steps_of(found)] == ["writer", "gate", "publish", RECORD_STEP]
    assert record_planned_by(found.root) == ["gate"]
    assert with_run_record(found) is found  # added once


def test_a_report_only_run_gets_its_own_gate() -> None:
    found = with_run_record(spec(SCAN))
    steps = steps_of(found)

    assert [s.id for s in steps] == ["scan", RECORD_GATE, RECORD_STEP]
    gate = steps[1]
    assert isinstance(gate, GateNode)
    assert (gate.title, gate.on_reject) == (RECORD_GATE_TITLE, "end")
    assert record_planned_by(found.root) == [RECORD_GATE]


def test_a_gate_that_may_not_run_does_not_plan_the_record() -> None:
    router = {
        "type": "router",
        "id": "pick",
        "routes": [
            {
                "id": "ask",
                "when": "true",
                "then": {"type": "sequence", "id": "asking", "steps": [GATE]},
            }
        ],
    }
    found = with_run_record(spec(SCAN, router))

    assert [s.id for s in steps_of(found)][-2:] == [RECORD_GATE, RECORD_STEP]


def test_the_stored_spec_is_not_changed() -> None:
    workflow = spec(SCAN)
    with_run_record(workflow)

    assert [s.id for s in steps_of(workflow)] == ["scan"]


# --- at a pull request's gate -------------------------------------------------------------------


async def test_the_pr_gate_plans_both_writes_and_the_record_is_optional() -> None:
    run = Run(spec(WRITER, GATE, PUBLISH))

    paused = await run.start()

    assert paused.waiting_at == "gate"
    plans = run.plans()
    assert [(p["node_id"], p["action"], p["optional"]) for p in plans] == [
        ("publish", "open_pr", False),
        (RECORD_STEP, "push_record", True),
    ]
    record = plans[1]
    assert record["fields"]["branch"] == BRANCH and record["fields"]["path"] == "runs/x/"
    assert "not yet" in record["body"]  # the preview: no pull request yet
    assert [p["kind"] for p in record["pending"]] == ["record"]
    # The pull request's provenance section names the record, since it is planned here.
    assert "runs/x/" in plans[0]["fields"]["provenance"]
    opened = next(a for n, a in run.world.plan_calls if n == "github.openPR")
    assert opened["record"] is True


async def test_approving_without_the_record_opens_the_pr_and_pushes_nothing() -> None:
    run = Run(spec(WRITER, GATE, PUBLISH))
    await run.start()

    done = await run.decide(GateDecision(decision="approve"))

    assert done.status == "completed"
    assert [n for n, _, _ in run.world.calls] == ["github.openPR"]
    assert run.world.pushes == 0
    assert run.of("run_record_skipped") == [{"reason": "not_approved"}]
    assert not run.of("run_record_pushed")
    ended = [e for e in run.sink.events if e.node_id == RECORD_STEP and e.type == "node_completed"]
    assert len(ended) == 1


async def test_approving_with_the_record_pushes_it_after_the_pr_and_it_holds_the_pr() -> None:
    run = Run(spec(WRITER, GATE, PUBLISH))
    await run.start()

    done = await run.decide(GateDecision(decision="approve", approve_writes=[RECORD_STEP]))

    assert done.status == "completed"
    assert [n for n, _, _ in run.world.calls] == ["github.openPR", "github.pushRunRecord"]
    # What the record step sends the tool (lessons 1): no argument of a spec, nothing but the
    # call, as the record step itself, after the pull request is open.
    [(_, arguments, node_id)] = [c for c in run.world.calls if c[0] == "github.pushRunRecord"]
    assert arguments == {} and node_id == RECORD_STEP
    assert PR in run.world.recorded["runs/x/"]
    [pushed] = run.of("run_record_pushed")
    assert pushed["branch"] == BRANCH and pushed["path"] == "runs/x/"
    assert str(pushed["url"]).endswith("/runs/x/summary.md") and pushed["commit"] == "c" * 40
    assert run.checked() == [("publish", "as_planned"), (RECORD_STEP, "as_planned")]
    decided = next(e for e in run.sink.events if e.type == "gate_decided")
    assert (decided.payload or {})["approve_writes"] == [RECORD_STEP]


async def test_a_gate_edit_still_reads_as_planned_with_the_record_line() -> None:
    """Lessons 22: the edit commit adds the gate to the branch's nodes, so the section the tool
    adds after approval lists one more node than the plan's; with the record line in it too."""
    run = Run(spec(WRITER, GATE, PUBLISH))
    await run.start()
    edit = FileEdit(node_id="writer", path="NOTES.md", content="edited\n")

    done = await run.decide(
        GateDecision(decision="approve", edits=[edit], approve_writes=[RECORD_STEP])
    )

    assert done.status == "completed"
    assert run.checked() == [("publish", "as_planned"), (RECORD_STEP, "as_planned")]
    opened = next(a for n, a, _ in run.world.calls if n == "github.openPR")
    assert opened["record"] is True and opened["expect"] == {"tip": "b" * 40}


async def test_a_refused_push_still_ends_the_run_completed() -> None:
    run = Run(spec(WRITER, GATE, PUBLISH))
    await run.start()
    run.world.refuse = "push_refused"

    done = await run.decide(GateDecision(decision="approve", approve_writes=[RECORD_STEP]))

    assert done.status == "completed"
    [failed] = run.of("run_record_failed")
    assert failed["code"] == "push_refused"
    assert "GitHub refused it" in str(failed["message"])
    assert not [e for e in run.sink.events if e.type == "node_failed"]
    assert run.sink.events[-1].type == "run_completed"


async def test_a_restart_between_the_plan_and_the_push_pushes_once() -> None:
    run = Run(spec(WRITER, GATE, PUBLISH))
    await run.start()
    run.world.die_after_push = True

    task = asyncio.create_task(
        run.decide(GateDecision(decision="approve", approve_writes=[RECORD_STEP]))
    )
    await asyncio.wait_for(run.world.pushed.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    done = await run.decide()  # the next attempt goes on from the checkpoint

    assert done.status == "completed"
    assert run.world.pushes == 1
    assert len(run.record_pushes()) == 2
    assert run.of("run_record_pushed")[-1]["already_recorded"] is True


# --- a report-only run: the record's own gate ----------------------------------------------------


async def test_a_report_only_run_stops_at_the_record_gate_and_approving_pushes() -> None:
    run = Run(spec(SCAN))

    paused = await run.start()

    assert paused.waiting_at == RECORD_GATE
    waiting = [e for e in run.sink.events if e.type == "gate_waiting"][-1]
    assert (waiting.payload or {})["title"] == RECORD_GATE_TITLE
    assert [(p["node_id"], p["optional"]) for p in run.plans()] == [(RECORD_STEP, False)]

    done = await run.decide(GateDecision(decision="approve"))

    assert done.status == "completed"
    assert run.world.pushes == 1
    assert len(run.of("run_record_pushed")) == 1


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        (GateDecision(decision="reject"), "rejected"),
        (GateDecision(decision="reject", source="expired"), "expired"),
    ],
)
async def test_rejecting_or_letting_the_record_gate_expire_ends_the_run_completed(
    decision: GateDecision, reason: str
) -> None:
    run = Run(spec(SCAN))
    await run.start()

    done = await run.decide(decision)

    assert done.status == "completed"
    assert run.world.pushes == 0 and not run.record_pushes()
    assert run.of("run_record_skipped") == [{"reason": reason}]
    decided = next(e for e in run.sink.events if e.type == "gate_decided")
    assert (decided.payload or {}).get("source") == ("expired" if reason == "expired" else None)
    assert run.sink.events[-1].type == "run_completed"


async def test_without_the_setting_nothing_is_added() -> None:
    run = Run(spec(SCAN))
    run.common["run_record"] = False

    done = await run.start()

    assert done.status == "completed"
    assert not run.world.calls and not run.world.plan_calls

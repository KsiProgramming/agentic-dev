"""Runs a workflow spec end to end on an `AgentRuntime`, and resumes one that was cut off or
paused at a gate."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command
from pydantic import JsonValue

from agentic_engine.adapt import (
    CHECKPOINT_KIND,
    Adaptation,
    AdaptationDecision,
    Checkpoint,
    CheckpointReached,
)
from agentic_engine.agent import AgentNodeResult, RunContext, sum_usage
from agentic_engine.artifacts import (
    ArtifactRef,
    ArtifactStore,
    GateArtifact,
    InMemoryArtifactStore,
    ref_of,
    write_artifact,
)
from agentic_engine.branches import BranchSaver
from agentic_engine.breakers import BreakerTripped
from agentic_engine.budget import BudgetMeter, budget_meter
from agentic_engine.events import (
    ADAPTATION_DECIDED,
    ARTIFACT_WRITTEN,
    BREAKER_TRIPPED,
    CHECKPOINT_REACHED,
    GATE_DECIDED,
    GATE_WAITING,
    NODE_STARTED,
    POLICY_LIMIT_EXCEEDED,
    PROVIDER_FALLBACK,
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_RESUMED,
    RUN_STARTED,
    SPEC_ADAPTED,
    EventSink,
    NullEventSink,
    RunEventLog,
)
from agentic_engine.gate import (
    FileChange,
    GateDecision,
    GateReview,
    GateReviewError,
    decided_payload,
)
from agentic_engine.graph.checkpoint import Checkpointer, thread_config
from agentic_engine.graph.compile import (
    CompiledWorkflow,
    compile_workflow,
    is_repo_ready,
    recursion_limit,
)
from agentic_engine.graph.fork import seed_rerun
from agentic_engine.graph.record_step import with_run_record
from agentic_engine.graph.state import (
    RunState,
    WorkflowRunResult,
    WorkflowRunStatus,
    initial_state,
)
from agentic_engine.integrate import BranchIntegrator
from agentic_engine.policy import APPROVAL_TTL_S, PLATFORM_POLICY, Policy, PolicyLimitExceeded
from agentic_engine.protect import folded_writers, mark_protected
from agentic_engine.providers import ResolvedProviders
from agentic_engine.spec import INPUT_WRITER, WorkflowSpec
from agentic_engine.spec.models import ProtectPolicy
from agentic_runtime import AgentRuntime, ProtectedPaths, ReadableWriters, ToolExecutor
from agentic_runtime.custom_tools import PinnedCustomTools
from agentic_runtime.mcp_resources import PinnedResources
from agentic_runtime.prompts import PinnedPrompts
from agentic_runtime.rules import RuleFolders
from agentic_runtime.skills import PinnedSkills

RUN_END = {"completed": RUN_COMPLETED, "failed": RUN_FAILED, "cancelled": RUN_CANCELLED}

BREAKER_CANCELLED_REASON = "Cancelled after a circuit breaker"
"""The `reason` of the `run_cancelled` event of a run whose person chose Cancel run at a pause."""


@dataclass(frozen=True)
class BreakerPause:
    """A run paused by a circuit breaker (13.7), and what its person decided: `trip` is the
    `breaker_tripped` event's payload and `node_id` the step it paused. `decision` is `approve`
    (Resume) or `reject` (Cancel run)."""

    node_id: str
    trip: Mapping[str, JsonValue]
    decision: GateDecision


async def run_workflow(
    spec: WorkflowSpec,
    runtime: AgentRuntime,
    input: str = "",
    *,
    run_id: UUID | None = None,
    sink: EventSink | None = None,
    checkpointer: Checkpointer | None = None,
    tools: ToolExecutor | None = None,
    policy: Policy = PLATFORM_POLICY,
    spent: Decimal = Decimal(0),
    review: GateReview | None = None,
    artifacts: ArtifactStore | None = None,
    integrator: BranchIntegrator | None = None,
    context: RunContext | None = None,
    saver: BranchSaver | None = None,
    inputs: Mapping[str, str] | None = None,
    providers: ResolvedProviders | None = None,
    readable: ReadableWriters | None = None,
    protected: ProtectedPaths | None = None,
    rules: RuleFolders | None = None,
    skills: PinnedSkills | None = None,
    prompts: PinnedPrompts | None = None,
    resources: PinnedResources | None = None,
    custom: PinnedCustomTools | None = None,
    cost_baselines: Mapping[str, JsonValue] | None = None,
    next_seq: int = 1,
    adaptation: Adaptation | None = None,
    run_record: bool = False,
) -> WorkflowRunResult:
    """Compile `spec`, run it with `input` for the first node, and summarise the outcome.

    A node that fails or is cancelled stops the run; its status becomes the run's status. If the
    caller is cancelled, the in-flight agent run is cancelled and `CancelledError` propagates.
    A cancel whose message is a `PolicyLimitExceeded` (the worker's wall-time stop) ends the run
    `failed`: `policy_limit_exceeded`, then `run_failed` with the reason as `error`. The run's
    agents are held to `policy` (see `compile_workflow`). With a budget, the run has already
    spent `spent`; once its spend reaches the budget it ends `failed` the same way, and the
    result says so.
    A gate pauses the run: it ends `waiting`, after `node_started` and `gate_waiting` (payload
    `title`, `prompt`, `artifact`, `ttl_s`, `expires_at`, `changes`, `run_artifacts`) for the
    gate, and
    `resume_workflow` continues it with the decision. `changes` are the files the writers that
    ran before the gate changed, from `review` (none without one), and an approval's edits are
    committed through it. The gate expires `ttl_s` after it paused (`expires_at`). An
    orchestrator whose body writes merges its tasks' branches through `integrator` (6.3).
    Every agent is told `context` about the run, after its instructions (the repository it
    works on: `RunContext`). Each step that may commit saves the run's branches through `saver`
    before it is checkpointed (12.2).
    A run that created its repo ends the attempt `suspended`, with no event: `resume_workflow`
    continues it, in an attempt that has the repo cloned.

    `inputs` are the run artifacts the run is given from its input (name → content, 7.7: its
    spec file as `spec-input.md`): written before the first step (`seed_inputs`). `providers` is
    the provider and model each agent runs on, as the run stored them (8.3); without it, each
    node's own, on Claude when it names none. `resume_workflow` and `rerun_workflow` take it too.

    `next_seq` is the seq of its first event: one past the events the worker wrote before it (the
    run's `repo_profile`, 9.1).

    With `run_record` (the run's frozen setting, 14.5), the run ends with the hidden `run_record`
    step, and `run_record.gate` before it when no gate of the workflow plans it
    (`with_run_record`). `resume_workflow` and `rerun_workflow` take it too.

    With `adaptation` (9.8), a failed step, a loop that sent its work back twice and a plan off
    the estimate pause the run at a checkpoint: `checkpoint_reached`, and the attempt ends
    `waiting` with the result's `checkpoint`. Without it, none of them does.

    Every step is written to `sink` in order: `run_started`, then per node `node_started`, its
    agent events and `node_<status>`, then `run_<status>`. An exception from the graph is logged
    as `run_failed` and re-raised.

    With `checkpointer`, the state is saved after each node in the thread of `run_id`, so
    `resume_workflow` can carry on after the last completed node.

    `tool` nodes call `tools`: give it the executor the runtime's agents use, so both reach the
    same per-run tools. A spec with a gate needs `checkpointer`. The run's artifacts are stored
    in `artifacts` (in memory without one); a run that pauses needs a store that outlives the
    attempt, as its checkpoints do.
    """
    log = RunEventLog(run_id or uuid4(), sink or NullEventSink(), next_seq=next_seq)
    if run_record:
        spec = with_run_record(spec)
    budget = budget_meter(policy, spent)
    if inputs and artifacts is None:
        artifacts = InMemoryArtifactStore()
    await _start(log, spec, input)
    await _emit_fallback(log, providers)
    start = await _initial(log, input, artifacts, inputs)
    return await _finish(
        log,
        lambda: compile_workflow(
            spec,
            runtime,
            log,
            checkpointer,
            tools,
            policy,
            budget,
            review,
            artifacts,
            integrator=integrator,
            context=context,
            saver=saver,
            providers=providers,
            readable=readable,
            protected=protected,
            rules=rules,
            skills=skills,
            prompts=prompts,
            resources=resources,
            custom=custom,
            cost_baselines=cost_baselines,
            adaptation=adaptation,
        ),
        start,
        _config(spec, log.run_id, custom),
        budget,
        review,
        ttl_s=policy.approval_ttl_s,
    )


async def resume_workflow(
    spec: WorkflowSpec,
    runtime: AgentRuntime,
    input: str = "",
    *,
    run_id: UUID,
    sink: EventSink,
    checkpointer: Checkpointer,
    next_seq: int,
    attempt: int,
    tools: ToolExecutor | None = None,
    decision: GateDecision | None = None,
    policy: Policy = PLATFORM_POLICY,
    spent: Decimal = Decimal(0),
    review: GateReview | None = None,
    artifacts: ArtifactStore | None = None,
    integrator: BranchIntegrator | None = None,
    context: RunContext | None = None,
    saver: BranchSaver | None = None,
    inputs: Mapping[str, str] | None = None,
    providers: ResolvedProviders | None = None,
    readable: ReadableWriters | None = None,
    protected: ProtectedPaths | None = None,
    rules: RuleFolders | None = None,
    skills: PinnedSkills | None = None,
    prompts: PinnedPrompts | None = None,
    resources: PinnedResources | None = None,
    custom: PinnedCustomTools | None = None,
    cost_baselines: Mapping[str, JsonValue] | None = None,
    breaker: BreakerPause | None = None,
    adapt: Adaptation | None = None,
    adaptation: AdaptationDecision | None = None,
    run_record: bool = False,
) -> WorkflowRunResult:
    """Carry on a run that an earlier attempt started, from its last checkpoint.

    Nodes that completed before are not run again; a node that was cut off runs again from its
    start. Writes `run_resumed` (payload `attempt`, `completed_nodes`) at `next_seq`, then the
    same events as `run_workflow`. A run with no checkpoint yet starts again from `input`, and
    one whose graph had already ended just reports its outcome.

    A run paused at a gate continues with `decision`: the gate logs `gate_decided`, then approve
    goes on to the next node and reject ends the run `cancelled`. Without a decision the run
    pauses at the gate again, and the pause is announced again. A `suspended` run (it created its
    repo) just goes on.

    A run a circuit breaker paused (13.7) continues with `breaker`: `gate_decided`
    (`source: "breaker"`) follows `run_resumed`. Resume (approve) goes on from the checkpoint, so
    the paused step runs again from its start, told why it was paused; Cancel run (reject) ends
    the run `cancelled` with `BREAKER_CANCELLED_REASON` and runs nothing.

    A run paused at an adaptation checkpoint (9.8) continues with `adaptation`, and `spec` is the
    revision it was decided on (the paused spec when it was rejected). `adaptation_decided` (and
    `spec_adapted` when a revision applied) follow `run_resumed`. Applied, the run goes on in
    place: the compiled graph of the revision resumes from the same checkpoint, completed nodes
    are not run again, and a failed step runs again from its start. Rejected, it goes on as
    without adaptation: the failed step's failure ends the run, the loop takes its next pass, the
    plan runs. `adapt` is how it may pause at later checkpoints, as for `run_workflow`.

    `spent` is what the run's earlier attempts spent: a run that has already spent its budget
    stops before it runs another node.
    """
    log = RunEventLog(run_id, sink, next_seq=next_seq)
    if run_record:
        spec = with_run_record(spec)
    budget = budget_meter(policy, spent)
    if inputs and artifacts is None:
        artifacts = InMemoryArtifactStore()
    resuming = breaker is not None and breaker.decision.decision == "approve"
    graph = compile_workflow(
        spec,
        runtime,
        log,
        checkpointer,
        tools,
        policy,
        budget,
        review,
        artifacts,
        integrator=integrator,
        context=context,
        saver=saver,
        providers=providers,
        readable=readable,
        protected=protected,
        rules=rules,
        skills=skills,
        prompts=prompts,
        resources=resources,
        custom=custom,
        cost_baselines=cost_baselines,
        paused={breaker.node_id: breaker.trip} if breaker is not None and resuming else None,
        adaptation=adapt,
    )
    config = _config(spec, run_id, custom)
    snapshot = await graph.aget_state(config)
    saved = snapshot.values
    results = saved.get("results", {})
    ran = dict.fromkeys(saved.get("order", []))  # a node in a loop runs once per iteration
    completed = [n for n in ran if results[n].status == "completed"]
    await log.emit(RUN_RESUMED, payload={"attempt": attempt, "completed_nodes": completed})
    if breaker is not None:
        decided = {**decided_payload(breaker.decision, {}), "source": "breaker"}
        await log.emit(GATE_DECIDED, node_id=breaker.node_id, payload=decided)
        if not resuming:
            await log.emit(RUN_CANCELLED, payload={"reason": BREAKER_CANCELLED_REASON})
            return _result(log, RunState(**saved) if saved else initial_state(""), "cancelled")
    if adaptation is not None:
        await _decided(log, adaptation)
        if adaptation.outcome == "rejected" and adaptation.checkpoint.kind == "step_failed":
            # The failed step's update was never saved: its failure ends the run, as it would have.
            node_id = adaptation.checkpoint.node_id
            await log.emit(RUN_FAILED, payload={"stopped_at": node_id})
            return _result(
                log, RunState(**saved) if saved else initial_state(""), "failed", stopped_at=node_id
            )
    if not saved:
        first = await _initial(log, input, artifacts, inputs)
        return await _finish(
            log, lambda: graph, first, config, budget, review, spec.protect, policy.approval_ttl_s
        )
    # A step cut off once its tasks had all saved their results has no `next`, but its tasks are
    # still in the checkpoint: the graph has not applied them, so it goes on. Only a graph that
    # ended has neither.
    if not snapshot.next and not snapshot.tasks:
        return await _report(log, RunState(**saved))
    asks = [i.value for task in snapshot.tasks for i in task.interrupts]
    resume: JsonValue = None
    if any(is_repo_ready(ask) for ask in asks):
        resume = True
    elif asks and decision:
        resume = decision.model_dump(mode="json")
    elif asks and adaptation is not None:
        resume = {"outcome": adaptation.outcome, "plan_changed": adaptation.plan_changed}
    start: Command[Any] | None = Command(resume=resume) if resume is not None else None
    return await _finish(
        log, lambda: graph, start, config, budget, review, spec.protect, policy.approval_ttl_s
    )


async def rerun_workflow(
    spec: WorkflowSpec,
    runtime: AgentRuntime,
    input: str = "",
    *,
    run_id: UUID,
    source_run: UUID,
    from_node: str,
    sink: EventSink,
    checkpointer: Checkpointer,
    next_seq: int = 1,
    tools: ToolExecutor | None = None,
    policy: Policy = PLATFORM_POLICY,
    spent: Decimal = Decimal(0),
    review: GateReview | None = None,
    artifacts: ArtifactStore | None = None,
    integrator: BranchIntegrator | None = None,
    context: RunContext | None = None,
    saver: BranchSaver | None = None,
    on_seeded: Callable[[dict[str, int]], Awaitable[None]] | None = None,
    inputs: Mapping[str, str] | None = None,
    providers: ResolvedProviders | None = None,
    readable: ReadableWriters | None = None,
    protected: ProtectedPaths | None = None,
    rules: RuleFolders | None = None,
    skills: PinnedSkills | None = None,
    prompts: PinnedPrompts | None = None,
    resources: PinnedResources | None = None,
    custom: PinnedCustomTools | None = None,
    cost_baselines: Mapping[str, JsonValue] | None = None,
    run_record: bool = False,
) -> WorkflowRunResult:
    """Start `run_id`, a rerun of `source_run` from its top-level step `from_node` (12.4), as
    `run_workflow` would, but from `source_run`'s checkpoint taken before that step
    (`fork.seed_rerun`): the steps before it are neither run nor charged again. `spec` is the
    new run's spec, the original's with that step's parameters edited at most. Before the
    graph runs, `on_seeded` is given the run artifacts the carried state refers to (name →
    latest version), for the caller to copy into the new run's store.

    `run_started` carries `rerun_from` (`run_id`, `node_id`) and `carried`, the steps the new
    run did not run again. A rerun from the first step carries nothing and starts from `input`.
    A thread already seeded (an attempt cut off before `run_started`) is not seeded again.
    Its events start at `next_seq` (after the `branches_restored` of its sandbox). Raises
    `StepNotFoundError` or `StepNotReachedError` before any event is written. A rerun from the
    first step is given `inputs` as `run_workflow` is; a later step's carries them."""
    log = RunEventLog(run_id, sink, next_seq=next_seq)
    if run_record:
        spec = with_run_record(spec)
    budget = budget_meter(policy, spent)
    if inputs and artifacts is None:
        artifacts = InMemoryArtifactStore()
    graph = compile_workflow(
        spec,
        runtime,
        log,
        checkpointer,
        tools,
        policy,
        budget,
        review,
        artifacts,
        integrator=integrator,
        context=context,
        saver=saver,
        providers=providers,
        readable=readable,
        protected=protected,
        rules=rules,
        skills=skills,
        prompts=prompts,
        resources=resources,
        custom=custom,
        cost_baselines=cost_baselines,
    )
    config = _config(spec, run_id, custom)
    carried = await seed_rerun(
        spec, graph, checkpointer, source_run=source_run, target_run=run_id, node_id=from_node
    )
    if carried is not None and on_seeded is not None:
        await on_seeded(artifact_versions(carried))
    seeded = (await graph.aget_state(config)).values
    await log.emit(
        RUN_STARTED,
        payload={
            "workflow_id": spec.id,
            "workflow_name": spec.name,
            "input": input,
            "rerun_from": {"run_id": str(source_run), "node_id": from_node},
            "carried": list(dict.fromkeys(seeded.get("order", []))),
        },
    )
    await _emit_fallback(log, providers)
    start = None if seeded else await _initial(log, input, artifacts, inputs)
    return await _finish(
        log, lambda: graph, start, config, budget, review, spec.protect, policy.approval_ttl_s
    )


async def seed_inputs(
    log: RunEventLog, store: ArtifactStore, inputs: Mapping[str, str]
) -> dict[str, ArtifactRef]:
    """Write the run artifacts the run is given from its input (7.7), each as version 1 by
    `INPUT_WRITER`, and log `artifact_written` for it (no node, `source: "input"`). One the store
    already holds from the input (an attempt cut off before its first checkpoint) is not written
    or logged again."""
    refs: dict[str, ArtifactRef] = {}
    for name, content in inputs.items():
        stored = await store.get(name)
        if stored is not None and stored.node_id == INPUT_WRITER:
            refs[name] = ref_of(stored)
            continue
        ref = await write_artifact(store, name, INPUT_WRITER, content)
        payload: dict[str, JsonValue] = ref.model_dump(
            mode="json", include={"name", "version", "media_type", "size", "sha256"}
        )
        payload["source"] = "input"
        await log.emit(ARTIFACT_WRITTEN, payload=payload)
        refs[name] = ref
    return refs


async def _initial(
    log: RunEventLog,
    input: str,
    artifacts: ArtifactStore | None,
    inputs: Mapping[str, str] | None,
) -> RunState:
    """The state a run starts from: `input` for its first step and, with `inputs`, the artifacts
    it is given (`seed_inputs`)."""
    state = initial_state(input)
    if inputs and artifacts is not None:
        state["artifacts"] = await seed_inputs(log, artifacts, inputs)
    return state


def artifact_versions(values: Mapping[str, Any]) -> dict[str, int]:
    """The latest version of each run artifact a carried state refers to, by name."""
    versions: dict[str, int] = {}
    refs: list[ArtifactRef] = list(values.get("artifacts", {}).values())
    refs += [r.artifact for r in values.get("results", {}).values() if r.artifact is not None]
    for ref in refs:
        versions[ref.name] = max(versions.get(ref.name, 0), ref.version)
    return versions


def _config(
    spec: WorkflowSpec, run_id: UUID, custom: PinnedCustomTools | None = None
) -> RunnableConfig:
    writes = custom.writing() if custom is not None else frozenset[str]()
    return {**thread_config(run_id), "recursion_limit": recursion_limit(spec, writes)}


async def _finish(
    log: RunEventLog,
    build: Callable[[], CompiledWorkflow],
    start: RunState | Command[Any] | None,
    config: RunnableConfig,
    budget: BudgetMeter | None = None,
    review: GateReview | None = None,
    protect: ProtectPolicy | None = None,
    ttl_s: int = APPROVAL_TTL_S,
) -> WorkflowRunResult:
    """Build the graph and invoke it from `start` (`None` continues from the checkpoint, a
    `Command` continues a paused gate), then report the end, or the pause at a gate. A failure
    to build is logged like one from the graph. A run that has spent its `budget`, before it
    starts or as it goes, ends `failed` (`_stopped`). A circuit breaker that trips (13.7) pauses
    the run (`_paused_by_breaker`), waiting `ttl_s`."""
    graph: CompiledWorkflow | None = None
    try:
        graph = build()
        if budget is not None:
            budget.check()
        final = await graph.ainvoke(start, config)
        paused = await _paused_gate(graph, config)
    except PolicyLimitExceeded as over:
        assert graph is not None, "only the graph and the budget check raise it"
        return await _stopped(log, graph, config, over)
    except BreakerTripped as tripped:
        assert graph is not None, "only the graph raises it"
        return await _paused_by_breaker(log, graph, config, tripped, ttl_s)
    except CheckpointReached as reached:
        assert graph is not None, "only the graph raises it"
        return await _paused_at_checkpoint(log, graph, config, reached.checkpoint)
    except asyncio.CancelledError as e:
        if over := next((a for a in e.args if isinstance(a, PolicyLimitExceeded)), None):
            await log_policy_stop(log, over)
            raise
        if tripped := next((a for a in e.args if isinstance(a, BreakerTripped)), None):
            assert graph is not None
            return await _paused_by_breaker(log, graph, config, tripped, ttl_s)
        # `task.cancel("cancelled by user")` names why; a bare cancel is the caller's.
        reason = next((a for a in e.args if isinstance(a, str) and a), "caller cancelled")
        await log.emit(RUN_CANCELLED, payload={"reason": reason})
        raise
    except Exception as exc:
        await log.emit(RUN_FAILED, payload={"error": f"{type(exc).__name__}: {exc}"})
        raise
    if paused is not None:
        state, node_id, request = paused
        if request.get("kind") == CHECKPOINT_KIND:
            found = Checkpoint.from_payload(None, cast(dict[str, JsonValue], request["checkpoint"]))
            return await _announce_checkpoint(log, state, found)
        if is_repo_ready(request):
            return _result(log, state, "suspended", waiting_at=node_id)
        return await _wait(log, *paused, review, protect)
    return await _report(log, final)


async def log_policy_stop(log: RunEventLog, over: PolicyLimitExceeded) -> None:
    """End a run that went over a policy limit: `policy_limit_exceeded`, then `run_failed` with
    the reason as `error`."""
    await log.emit(POLICY_LIMIT_EXCEEDED, node_id=over.node_id, payload=over.payload())
    await log.emit(RUN_FAILED, payload={"error": over.reason})


async def _stopped(
    log: RunEventLog, graph: CompiledWorkflow, config: RunnableConfig, over: PolicyLimitExceeded
) -> WorkflowRunResult:
    """End a run its graph stopped over a policy limit (its budget), and summarise it from its
    last checkpoint, if it has one."""
    await log_policy_stop(log, over)
    state = initial_state("")
    if graph.checkpointer is not None and (saved := (await graph.aget_state(config)).values):
        state = RunState(**saved)
    return _result(log, state, "failed", stopped_at=over.node_id)


async def _paused_by_breaker(
    log: RunEventLog,
    graph: CompiledWorkflow,
    config: RunnableConfig,
    tripped: BreakerTripped,
    ttl_s: int,
) -> WorkflowRunResult:
    """Pause a run whose step tripped a circuit breaker (13.7): the running steps already ended
    `node_cancelled`. Writes `breaker_tripped`, then `gate_waiting` on the same node (payload
    `breaker`, `ttl_s`, `expires_at`), and ends the attempt `waiting`. The run goes on from its
    last checkpoint when a person resumes it: the tripped step runs again from its start."""
    state = initial_state("")
    if graph.checkpointer is not None and (saved := (await graph.aget_state(config)).values):
        state = RunState(**saved)
    await log.emit(BREAKER_TRIPPED, node_id=tripped.node_id, payload=tripped.payload())
    waiting: dict[str, JsonValue] = {
        "breaker": tripped.breaker,
        "reason": tripped.reason,
        "ttl_s": ttl_s,
        "expires_at": (datetime.now(UTC) + timedelta(seconds=ttl_s)).isoformat(),
    }
    await log.emit(GATE_WAITING, node_id=tripped.node_id, payload=waiting)
    return _result(log, state, "waiting", waiting_at=tripped.node_id)


async def _paused_at_checkpoint(
    log: RunEventLog, graph: CompiledWorkflow, config: RunnableConfig, checkpoint: Checkpoint
) -> WorkflowRunResult:
    """Pause a run whose step failed and so raised a checkpoint (9.8): its update was not saved,
    so the run goes on from the step."""
    state = initial_state("")
    if graph.checkpointer is not None and (saved := (await graph.aget_state(config)).values):
        state = RunState(**saved)
    return await _announce_checkpoint(log, state, checkpoint)


async def _announce_checkpoint(
    log: RunEventLog, state: RunState, checkpoint: Checkpoint
) -> WorkflowRunResult:
    """Write `checkpoint_reached` and end the attempt `waiting`: a person or the Architect decides
    what happens next, in the same attempt (a policy stop, a cancel and a breaker never get
    here)."""
    await log.emit(CHECKPOINT_REACHED, node_id=checkpoint.node_id, payload=checkpoint.payload())
    waiting = _result(log, state, "waiting", waiting_at=checkpoint.node_id)
    return waiting.model_copy(update={"checkpoint": checkpoint.payload()})


async def _decided(log: RunEventLog, decision: AdaptationDecision) -> None:
    """`adaptation_decided`, then `spec_adapted` when a revision applied (9.8)."""
    node_id = decision.checkpoint.node_id
    accepted: list[JsonValue] = [*decision.accepted]
    decided: dict[str, JsonValue] = {
        "outcome": decision.outcome,
        "accepted": accepted,
        "source": decision.source,
        "adaptation_id": decision.adaptation_id,
    }
    await log.emit(ADAPTATION_DECIDED, node_id=node_id, payload=decided)
    if decision.outcome == "applied" and decision.revision is not None:
        counts: dict[str, JsonValue] = {**decision.counts}
        changed: list[JsonValue] = [*decision.changed]
        adapted: dict[str, JsonValue] = {
            "revision": decision.revision,
            "adaptation_id": decision.adaptation_id,
            "ops": counts,
            "changed": changed,
            "source": decision.source,
        }
        await log.emit(SPEC_ADAPTED, node_id=node_id, payload=adapted)


async def _paused_gate(
    graph: CompiledWorkflow, config: RunnableConfig
) -> tuple[RunState, str, dict[str, JsonValue]] | None:
    """If the run stopped at an interrupt (a gate, or after creating its repo): its state, the
    node's id and what it asks."""
    if graph.checkpointer is None:
        return None
    snapshot = await graph.aget_state(config)
    for task in snapshot.tasks:
        if task.interrupts:
            request = cast(dict[str, JsonValue], task.interrupts[0].value)
            return RunState(**snapshot.values), task.name, request
    return None


def _unset_keys(c: FileChange) -> set[str]:
    """The optional keys of `c` left out of a gate's payload: the protection of an unprotected
    file, and the `why` that was not computed."""
    out = set[str]() if c.protected else {"protected", "rule"}
    if c.why is None:
        out.add("why")
    return out


async def _wait(
    log: RunEventLog,
    state: RunState,
    gate_id: str,
    request: dict[str, JsonValue],
    review: GateReview | None,
    protect: ProtectPolicy | None = None,
) -> WorkflowRunResult:
    """Announce the pause at `gate_id`, with the files the writers that completed before it
    changed, the run artifacts so far (`run_artifacts`: the latest version of each, by name) and
    when the gate expires (`expires_at`, its `ttl_s` from now). If the files cannot be read, the
    gate pauses without them and says why (`changes_error`)."""
    ran = [n for n in dict.fromkeys(state["order"]) if state["results"][n].status == "completed"]
    ran += [key for n in ran for key in _task_writers(state["results"][n])]
    ran = list(dict.fromkeys(ran))  # an integrated orchestrator is its own writer (6.3)
    frozen = state.get("frozen", {})
    ran = folded_writers(ran, frozen)
    changes: list[FileChange] = []
    error: str | None = None
    if review is not None:
        try:
            changes = mark_protected(await review.changes(ran), frozen, protect)
        except GateReviewError as e:
            error = str(e)
    # `protected` and `rule` are in the payload only for a protected file (13.5), `why` only
    # when it was computed (14.2).
    shown: list[JsonValue] = [
        c.model_dump(
            mode="json",
            by_alias=True,
            exclude=_unset_keys(c),
        )
        for c in changes
    ]
    payload: dict[str, JsonValue] = {**request, "changes": shown}
    payload["run_artifacts"] = [
        GateArtifact.model_validate(ref.model_dump(exclude={"sha256"})).model_dump(mode="json")
        for _, ref in sorted(state.get("artifacts", {}).items())
    ]
    if error is not None:
        payload["changes_error"] = error
    # What approving does (13.8): the plans of the writes this gate guards, in run order.
    if plans := gate_plans(state, gate_id):
        payload["plans"] = plans
    if isinstance(ttl := request.get("ttl_s"), int):
        payload["expires_at"] = (datetime.now(UTC) + timedelta(seconds=ttl)).isoformat()
    await log.emit(NODE_STARTED, node_id=gate_id)
    await log.emit(GATE_WAITING, node_id=gate_id, payload=payload)
    return _result(log, state, "waiting", waiting_at=gate_id)


def gate_plans(state: RunState, gate_id: str) -> list[JsonValue]:
    """The plans `gate_id` made of the writes it guards (13.8), as the state holds them."""
    return [
        entry["plan"]
        for entry in state.get("write_plans", {}).values()
        if entry.get("gate") == gate_id
    ]


def _task_writers(result: AgentNodeResult) -> list[str]:
    """The writers an orchestrator names in its `data` (`writers`): its own id once its tasks'
    branches were merged into its integration branch (6.3), so a gate after it shows that branch;
    without an integrator, each task's writer key (6.1), so it shows each task's branch."""
    writers = (result.data or {}).get("writers")
    return [w for w in writers if isinstance(w, str)] if isinstance(writers, list) else []


async def _report(log: RunEventLog, final: RunState) -> WorkflowRunResult:
    order = final["order"]
    stopped_at = next((i for i in order if final["results"][i].status != "completed"), None)
    status = final["results"][stopped_at].status if stopped_at else "completed"
    end: dict[str, JsonValue] = {"stopped_at": stopped_at} if stopped_at else {}
    await log.emit(RUN_END[status], payload=end)
    return _result(log, final, status, stopped_at=stopped_at)


def _result(
    log: RunEventLog,
    state: RunState,
    status: WorkflowRunStatus,
    *,
    stopped_at: str | None = None,
    waiting_at: str | None = None,
) -> WorkflowRunResult:
    # The run's path first, then the nodes off it (inside a parallel's branches).
    results = {node_id: state["results"][node_id] for node_id in state["order"]}
    results.update(state["results"])
    return WorkflowRunResult(
        run_id=log.run_id,
        status=status,
        text=state["last_text"],
        order=state["order"],
        results=results,
        # Checkpoints saved before phase 1.9 have no `usage`.
        usage=sum_usage(state.get("usage") or [r.usage for r in results.values()]),
        stopped_at=stopped_at,
        waiting_at=waiting_at,
        # Checkpoints saved before phase 4.3 have no `artifacts`.
        artifacts=state.get("artifacts", {}),
    )


async def record_unstarted_run(
    spec: WorkflowSpec,
    input: str,
    *,
    run_id: UUID,
    sink: EventSink,
    status: Literal["failed", "cancelled"],
    reason: str,
) -> None:
    """Log a run that ended before its first node, e.g. because its sandbox could not be created:
    `run_started`, then `run_failed` (payload `error`) or `run_cancelled` (payload `reason`)."""
    log = RunEventLog(run_id, sink)
    await _start(log, spec, input)
    key = "error" if status == "failed" else "reason"
    await log.emit(RUN_END[status], payload={key: reason})


async def record_unloadable_run(
    input: str,
    *,
    run_id: UUID,
    sink: EventSink,
    reason: str,
    workflow_id: str | None = None,
    workflow_name: str | None = None,
) -> None:
    """Log a run whose spec could not be loaded (12.1): `run_started` with the workflow's id and
    name as far as they could be read, then `run_failed` with `reason`."""
    log = RunEventLog(run_id, sink)
    await _emit_start(log, workflow_id, workflow_name, input)
    await log.emit(RUN_END["failed"], payload={"error": reason})


async def _emit_fallback(log: RunEventLog, providers: ResolvedProviders | None) -> None:
    """`provider_fallback` for a run whose agents were kept on Claude because a trigger started
    it (8.3): once, as the run begins (an attempt that resumes it does not say it again)."""
    if providers is None or not providers.fallback:
        return
    nodes: list[JsonValue] = [*providers.fallback]
    await log.emit(
        PROVIDER_FALLBACK,
        payload={"nodes": nodes, "reason": "triggered", "provider": providers.default},
    )


async def _start(log: RunEventLog, spec: WorkflowSpec, input: str) -> None:
    await _emit_start(log, spec.id, spec.name, input)


async def _emit_start(
    log: RunEventLog, workflow_id: str | None, workflow_name: str | None, input: str
) -> None:
    await log.emit(
        RUN_STARTED,
        payload={"workflow_id": workflow_id, "workflow_name": workflow_name, "input": input},
    )

"""The run event log: the envelope the engine emits for every step of a run, and where it goes.

A run's events form one ordered stream: engine lifecycle events (`run_*`, `node_*`) and every
`AgentEvent` the runtime streams, tagged with its node. `seq` gives the order (1, 2, …, no gaps).
The engine never touches a database; an `EventSink` (e.g. `agentic_store.PostgresEventSink`)
persists the stream.
"""

import json
from datetime import UTC, datetime
from typing import Annotated, Final, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_runtime import AgentEvent, ToolCall, agent_event_adapter

type RunStatus = Literal["running", "waiting", "completed", "failed", "cancelled"]

RUN_STARTED: Final = "run_started"
RUN_RESUMED: Final = "run_resumed"
RUN_COMPLETED: Final = "run_completed"
RUN_FAILED: Final = "run_failed"
RUN_CANCELLED: Final = "run_cancelled"
NODE_STARTED: Final = "node_started"
NODE_COMPLETED: Final = "node_completed"
NODE_FAILED: Final = "node_failed"
NODE_CANCELLED: Final = "node_cancelled"
GATE_WAITING: Final = "gate_waiting"
GATE_DECIDED: Final = "gate_decided"
EVIDENCE_COLLECTED: Final = "evidence_collected"
"""A gate's checks ran on a writer's work (13.3), before the gate: the evidence pack
(`gate`, `node`, `path`, `checks`, `rounds_left`) and `sent_back`, whether a failed
required check sent the work back to the writer without a pause."""
FEATURES_CHECKED: Final = "features_checked"
"""A features loop graded a pass (13.10), by the engine and never by an agent: `loop`, `pass` (0 is
the baseline, before the coder's first pass), `smoke` (`status`, `exit_code`, `reason`,
`output_tail`; null at the baseline), `named` (the feature the next pass works on), `passing`,
`total` and `features`: `{id, title, state, tests, first_passed_at_pass}`, the state one of
`passing`, `failing`, `regressed`, `stuck` and `not_checked`."""
WRITES_PLANNED: Final = "writes_planned"
"""The engine asked each outward write a gate guards for its plan (13.8), before the gate paused:
the `gate` and its `plans` (`agentic_runtime.plans.WritePlan`), in run order. A plan that would
fail is among them, with its `error`."""
WRITE_CHECKED: Final = "write_checked"
"""An outward write ran against the plan a person approved (13.8): the `gate`, the `plan`, the
`result` (the tool's structured answer), the `outcome` (`as_planned`, `differs` or `stale`) and
the `differences` (`{field, planned, actual}`). `stale` is a write the tool refused because what
it was planned against changed: nothing was written."""
REVIEW_COLLECTED: Final = "review_collected"
"""A gate read the independent review's findings (13.6), before the gate: the report it read
(`from`, `version`), `counts` by severity, how many findings `blocking`, the `failed_lenses`, the
`rounds_left` and `sent_back`, whether blocking findings sent the work back without a pause."""
LOOP_ITERATION_STARTED: Final = "loop_iteration_started"
"""A loop starts an iteration: `iteration` (from 1)."""
LOOP_CONDITION_EVALUATED: Final = "loop_condition_evaluated"
"""A loop checked its `until` after an iteration: `iteration`, `result`."""
MAP_ITEM_STARTED: Final = "map_item_started"
"""A map starts running its body for one item: `index` (from 0), `item`."""
MAP_ITEM_COMPLETED: Final = "map_item_completed"
"""A map's body ended for one item: `index`, `status`, and `error` if it did not complete."""
PARALLEL_BRANCH_STARTED: Final = "parallel_branch_started"
"""A parallel starts one of its branches: `index` (from 0), `branch_id`."""
PARALLEL_BRANCH_COMPLETED: Final = "parallel_branch_completed"
"""A parallel's branch ended: `index`, `branch_id`, `status` (`cancelled` once the parallel's
join was decided without it), and `error` if it did not complete."""
POLICY_LIMIT_EXCEEDED: Final = "policy_limit_exceeded"
"""The run went over a policy limit: `limit`, `value` (the limit) and `observed`; the node that
hit it, if one did. A `node_failed` or `run_failed` naming the reason follows. For
`limit: "budget_usd"` the amounts are USD decimal strings, and `model` names a model with no price
when that is why the budget could not be held."""
BREAKER_TRIPPED: Final = "breaker_tripped"
"""A circuit breaker tripped on a step (13.7), after the running steps ended `node_cancelled`:
`breaker` (`repeat`), `trigger` (`calls` or `errors`), `threshold`, `observed`, `details` (what
was seen: the tool, its arguments cut short, its error; never file content) and `reason`, a fixed
sentence. `gate_waiting` follows on the same node, with `breaker`, and the run waits for a person
to resume or cancel it."""
CHECKPOINT_REACHED: Final = "checkpoint_reached"
"""A run with adaptation on paused at a checkpoint (9.8), detected by the engine: `kind`
(`step_failed`, `reviewer_rejected` or `plan_off_estimate`), `node_id` and `details` (data about
it: the error, the last answer, the plan's tasks; cut and never instructions). The attempt ends
`waiting`; the Architect is asked for a change in the same attempt."""
ADAPTATION_STARTED: Final = "adaptation_started"
"""The Architect was asked to propose a change at a checkpoint (9.8): `adaptation_id`, the id of
its draft."""
ADAPTATION_PROPOSED: Final = "adaptation_proposed"
"""The Architect's proposal at a checkpoint (9.8): `adaptation_id`, `status` (`valid`), `class`
(`params` or `structural`, from the platform's rules), `changes` (op counts by kind) and `auto`,
whether it applies without a person."""
ADAPTATION_DECIDED: Final = "adaptation_decided"
"""A proposal was decided (9.8): `outcome` (`applied` or `rejected`), `accepted` (the op indices
taken) and `source` (`auto`, `autonomous`, `person`, `expired`)."""
SPEC_ADAPTED: Final = "spec_adapted"
"""The run's spec got a new revision (9.8): `revision`, `adaptation_id`, `ops` (counts by kind),
`changed` (the node ids added, removed or changed) and `source`."""
CHECKPOINT_SKIPPED: Final = "checkpoint_skipped"
"""A checkpoint was not adapted (9.8): `reason`, one of a fixed set (`cap_reached`, `no_budget`,
`no_proposal`, `not_valid`, `provider_failed`); the run goes on as if adaptation were off."""
PLAN_DROPPED: Final = "plan_dropped"
"""An orchestrator's own parameters changed at its plan checkpoint, so its plan was dropped and its
hub is asked again (9.8): `round`."""

PR_OPENED: Final = "pr_opened"
"""A publishing tool node opened a pull request: `url`, `number`, `head`, `base`, `commit`."""
RUN_RECORD_PUSHED: Final = "run_record_pushed"
"""The run's record was pushed to its repo (14.5): `branch` (`agentic/runs/v1`), `path`
(`runs/<run id>/`), `commit` and `url` (`summary.md` on GitHub). `already_recorded` when a step
run again found it there and pushed nothing."""
RUN_RECORD_SKIPPED: Final = "run_record_skipped"
"""The run's record was not pushed (14.5): `reason`, `not_approved` (the gate's approval did not
list it), `rejected` or `expired` (its own gate, `run_record.gate`). The run still completes."""
RUN_RECORD_FAILED: Final = "run_record_failed"
"""The run's record could not be pushed (14.5): `code` (`push_refused`, `push_failed`,
`retries_exhausted`, ...) and `message`, fixed text. The run still completes."""
REPO_CREATED: Final = "repo_created"
"""A tool node created the run's repo: `full_name`, `url`, `default_branch`, `private`, and
`created` (false if an earlier attempt of the run created it). The run then stops its attempt
and goes on in a new one, which clones the repo."""

ROUTE_CHOSEN: Final = "route_chosen"
"""A router chose its route (4.6), before the route starts: `route` (a route id, or `default`),
`mode` (`rule` or `classifier`) and `reason`: the condition that held, or the classifier's
answer."""

PLAN_MADE: Final = "plan_made"
"""An orchestrator's hub planned its tasks (6.1), before any worker starts: `tasks` (`id` and
`title` of each, in plan order), `reason` and `round` (1 for the first plan, then one more per
replan, 6.2)."""
REPLAN_STARTED: Final = "replan_started"
"""A task of an orchestrator failed and its hub is asked to plan again (6.2), once every task of
the round ended: `round` (the plan's to come), `failed` (`id` and `error` of each task that did not
complete) and `dropped` (the ids of the tasks that never started)."""
BRANCH_INTEGRATED: Final = "branch_integrated"
"""An orchestrator whose body writes merged the branches of its completed tasks into its
integration branch (6.3), once a round's tasks ended: `round`, `branch`
(`agent/<run>/<orchestrator>`), `head` (its tip), `merged` and `empty` (task ids: merged by now,
in plan order, and with nothing to merge) and `conflicts` (`id` and conflicting `paths` of each
task that could not be merged; that task then counts as failed)."""
BRANCH_SAVED: Final = "branch_saved"
"""A writer's or an integration branch was saved outside the sandbox (12.2), when a step that may
commit returned and before it was checkpointed: `key` (the writer key: a node id,
`<orchestrator>.<task>`, or the orchestrator for its integration branch), `branch`, `kind`
(`writer` or `integration`), `version` (from 1, one more each time its tip moved), `head` (its
tip), `commits` (on top of the run's base) and `size` (the bundle's bytes). Its `node_id` is the
node the key belongs to (a task writer's orchestrator)."""
BRANCH_SAVE_FAILED: Final = "branch_save_failed"
"""A branch could not be saved (12.2): `key`, `branch` and `error`. The step still completes; its
commits stay only in the sandbox. Not repeated for the same tip."""
BRANCHES_RESTORED: Final = "branches_restored"
"""A fresh sandbox got the run's saved branches back before its graph resumed (12.2):
`branches` (`branch` and `head` of each)."""
REPO_PROFILE: Final = "repo_profile"
"""The run's profile of its repository at its base commit was built or reused (9.1), before its
first step: `status` (`built`, `reused` or `failed`), `repo` and `sha` (the cache key, with the
run's workspace), `profiler_version`, `built_by_run_id` (the run that built it), `summary` (`ok`,
`failed` or `skipped`), `ms`, and a fixed `reason` or `summary_error` when something failed. The
summary call's `usage` is logged just before it, run-level (no node)."""
TASK_STARTED: Final = "task_started"
"""An orchestrator starts its body for one planned task: `index` (from 0), `task_id`, `title`.
The worker's events carry `item`, the task's index, as a map item's do."""
TASK_COMPLETED: Final = "task_completed"
"""An orchestrator's body ended for one task: `index`, `task_id`, `status` (`cancelled` once
another task did not complete; `dropped` when it never started because a task failed and the hub
will replan, 6.2), and `error` if it did not complete."""

PROTECTED_PATH_REFUSED: Final = "protected_path_refused"
"""A writer tried to change a protected path (13.5) and a repo tool refused: `tool`
(`repo.write_file` or `repo.commit`), `path` and `rule`: `kind` (`default`, `workflow` or
`frozen`) with the `pattern` (default, workflow) or the `writer` and `gate` that approved the file
(frozen); `task` is the task's writer key inside an orchestrator. Never the file's content. A
refusal does not pause or send back the run."""

RULE_FILE_LOADED: Final = "rule_file_loaded"
"""A repo tool result an agent got named a folder's rule file (15.1): `path`, `chars`, `cut` (the
file was longer than the cap), `budget_spent` (the agent's rules budget was spent, so the file was
named but not given), `tool` and `call_id` of the tool call it came with (when the engine saw it).
Never the file's text: the console shows what the run stored (`GET /runs/{id}`)."""

SKILL_LOADED: Final = "skill_loaded"
"""An agent loaded a skill or read one of its files (15.3): `skill`, `version`, `path` (`SKILL.md`
for a load), `chars`, `cut`, `tool` and `call_id` of the call (when the engine saw it). Never the
skill's text."""

RESOURCE_READ: Final = "resource_read"
"""An agent read an MCP resource, or was refused one (15.9): `connection`, `uri` (as asked),
`grant` (the granted URI or template, when one allowed it), `code` (`ok` or a fixed code), `bytes`,
`ms`, `cut`, `call_id` of the agent's call (when the engine saw it) and `task` inside an
orchestrator. Never the resource's content."""

CUSTOM_TOOL_REQUEST: Final = "custom_tool_request"
"""A call of a team's own tool went out (15.4): `tool` (`custom.<id>`), `version`, `connection`,
`kind` (`http` or `mcp`), `method`, `host`, `path`, `status`, `ms`, `bytes_out`, `bytes_in` and
`call_id` of the agent's call (when the engine saw it). Never the arguments, the body or a
header."""

ARTIFACT_WRITTEN: Final = "artifact_written"
"""A node wrote a run artifact (4.3), before its `node_completed`: `name`, `version`,
`media_type`, `size` (bytes) and `sha256`. The content is in the run's artifact store."""

PROVIDER_FALLBACK: Final = "provider_fallback"
"""A run a trigger started (Jira, GitHub) stays on Claude (8.3), once, after `run_started`:
`nodes` (the ids of the agents that asked for Copilot, from the node, the workflow or the
workspace and run on Claude instead), `reason` (`triggered`) and `provider` (`claude`)."""

RUN_END_STATUS: Final[dict[str, RunStatus]] = {
    RUN_COMPLETED: "completed",
    RUN_FAILED: "failed",
    RUN_CANCELLED: "cancelled",
}
"""The run status each final run event sets."""


class RunEvent(BaseModel):
    """One row of the run event log. For agent events, `type` is the `AgentEvent` type and
    `payload` is the serialised event; payloads are data, never instructions. The events of a
    node inside a map also carry `item`, the index of the item it ran for, and those of a node
    inside a parallel `branch`, the index of its branch."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    seq: Annotated[int, Field(ge=1)]
    type: Annotated[str, Field(min_length=1)]
    node_id: str | None = None
    payload: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    created_at: datetime

    def agent_event(self) -> AgentEvent:
        """The `AgentEvent` this row holds. Raises `ValidationError` for lifecycle events."""
        return agent_event_adapter.validate_python(
            {k: v for k, v in self.payload.items() if k not in ("item", "branch")}
        )


class EventSink(Protocol):
    """Receives a run's events in `seq` order. A sink that raises stops the run."""

    async def emit(self, event: RunEvent) -> None: ...


class InMemoryEventSink:
    """Keeps events in a list; for tests."""

    def __init__(self) -> None:
        self.events: list[RunEvent] = []

    async def emit(self, event: RunEvent) -> None:
        self.events.append(event)


class NullEventSink:
    """Drops every event."""

    async def emit(self, event: RunEvent) -> None:
        pass


class RunEventLog:
    """Numbers a run's events and hands them to a sink. A resumed run starts at `next_seq`, one
    past the last event its earlier attempts wrote, so the stream has no gaps."""

    def __init__(self, run_id: UUID, sink: EventSink, *, next_seq: int = 1) -> None:
        self.run_id = run_id
        self._sink = sink
        self._seq = next_seq - 1
        self._calls: dict[tuple[str, str, str], str] = {}

    async def emit(
        self,
        type: str,
        *,
        node_id: str | None = None,
        payload: dict[str, JsonValue] | None = None,
        item: int | None = None,
        branch: int | None = None,
    ) -> None:
        """Write one event. `item` tags the event of a node that runs inside a map, `branch` one
        inside a parallel."""
        if item is not None:
            payload = {**(payload or {}), "item": item}
        if branch is not None:
            payload = {**(payload or {}), "branch": branch}
        # `seq` is taken before the await, so it follows emit order.
        self._seq += 1
        await self._sink.emit(
            RunEvent(
                run_id=self.run_id,
                seq=self._seq,
                type=type,
                node_id=node_id,
                payload=payload or {},
                created_at=datetime.now(UTC),
            )
        )

    def call_id(self, node_id: str, name: str, arguments: dict[str, JsonValue]) -> str | None:
        """The id of `node_id`'s latest tool call `name` with `arguments`, as the agent's events
        told it, so an event about what the call did can name it."""
        return self._calls.get((node_id, name, json.dumps(arguments, sort_keys=True)))

    async def agent_event(
        self, node_id: str, event: AgentEvent, item: int | None = None, branch: int | None = None
    ) -> None:
        if isinstance(event, ToolCall):
            key = (node_id, event.name, json.dumps(event.arguments, sort_keys=True))
            self._calls[key] = event.call_id
        await self.emit(
            event.type,
            node_id=node_id,
            payload=agent_event_adapter.dump_python(event, mode="json"),
            item=item,
            branch=branch,
        )

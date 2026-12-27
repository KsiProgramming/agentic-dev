"""How a golden run got to its result (17.2): counts read from its events, and a score of them.
Pure and deterministic: no model reads anything.

The score is the mean of the parts that apply (`PARTS`), each from 0 to 1. A part with nothing to
measure (no price, no usual figure, no call) is left out and named, never counted as 0."""

from collections.abc import Mapping, Sequence
from typing import Final, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.breakers import canonical_arguments
from agentic_engine.golden.cases import Usual
from agentic_engine.golden.outcome import GoldenUsage, Trajectory
from agentic_engine.spec.models import WRITE_TOOLS

WASTE: Final = "waste"
STEPS: Final = "steps"
COST: Final = "cost"
TIME: Final = "time"
GATES: Final = "gates"
PARTS: Final = (WASTE, STEPS, COST, TIME, GATES)

FULL_UP_TO: Final = 1.5
"""Times the case's usual figure that still gets full marks."""
ZERO_AT: Final = 4.0
"""Times the usual figure at which a part is 0; in between it falls in a straight line."""


class Event(Protocol):
    """What is read of a run's event (`RunEvent` has these)."""

    @property
    def type(self) -> str: ...

    @property
    def node_id(self) -> str | None: ...

    @property
    def payload(self) -> Mapping[str, JsonValue]: ...


class TrajectoryScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float
    parts: dict[str, float] = Field(default_factory=dict[str, float])
    left_out: dict[str, str] = Field(
        default_factory=dict[str, str], description="Why each missing part does not apply."
    )
    counts: Trajectory


type _AgentKey = tuple[str | None, JsonValue, JsonValue]
"""`(node, map item or task, parallel branch)`: what tells one agent run from another. A later
pass of a loop is the same key again, told apart by its `node_started`."""


def _key(event: Event) -> _AgentKey:
    return event.node_id, event.payload.get("item"), event.payload.get("branch")


def read_trajectory(events: Sequence[Event], ends: str) -> Trajectory:
    """The counts of a run whose case expects it to stop at `ends` (a gate, or `completed`).

    A call is repeated when the same agent run made it before with the same arguments and has
    written nothing since. A send-back is a pass of a loop after its first; a features loop goes
    round by design, so its passes are none. A pause anywhere but at `ends`, or of a circuit
    breaker, is unplanned."""
    features = {str(e.payload.get("loop")) for e in events if e.type == "features_checked"}
    seen: dict[_AgentKey, set[str]] = {}
    started: set[_AgentKey] = set()
    agents = 0
    calls: dict[tuple[_AgentKey, JsonValue], int] = {}
    wasted: list[bool] = []
    failed = repeated = send_backs = pauses = 0
    for event in events:
        key = _key(event)
        payload = event.payload
        match event.type:
            case "node_started":
                seen.pop(key, None)
                started.discard(key)
            case "replan_started":
                # A hub plans again without starting anew.
                seen = {k: v for k, v in seen.items() if k[0] != event.node_id}
            case "usage" if key not in started:
                started.add(key)
                agents += 1
            case "tool_call":
                name = str(payload.get("name"))
                arguments = payload.get("arguments")
                text = canonical_arguments(arguments if isinstance(arguments, dict) else {})
                before = seen.setdefault(key, set())
                again = f"{name} {text}" in before
                if name in WRITE_TOOLS:
                    before.clear()
                before.add(f"{name} {text}")
                repeated += again
                calls[key, payload.get("call_id")] = len(wasted)
                wasted.append(again)
            case "tool_result" if payload.get("is_error"):
                index = calls.get((key, payload.get("call_id")))
                if index is not None:
                    failed += 1
                    wasted[index] = True
            case "loop_iteration_started":
                iteration = payload.get("iteration")
                if event.node_id not in features and isinstance(iteration, int) and iteration > 1:
                    send_backs += 1
            case "gate_waiting":
                if event.node_id != ends or payload.get("breaker"):
                    pauses += 1
            case "checkpoint_reached":
                pauses += 1
            case _:
                pass
    return Trajectory(
        agents=agents,
        tool_calls=len(wasted),
        failed_calls=failed,
        repeated_calls=repeated,
        wasted_calls=sum(wasted),
        send_backs=send_backs,
        unplanned_pauses=pauses,
    )


def _against(figure: float, usual: float) -> float:
    ratio = figure / usual
    return max(0.0, min(1.0, (ZERO_AT - ratio) / (ZERO_AT - FULL_UP_TO)))


def score_trajectory(
    trajectory: Trajectory, usual: Usual | None, usage: GoldenUsage, seconds: float
) -> TrajectoryScore:
    parts: dict[str, float] = {}
    left_out: dict[str, str] = {}
    if trajectory.tool_calls:
        parts[WASTE] = 1 - trajectory.wasted_calls / trajectory.tool_calls
    else:
        left_out[WASTE] = "the run made no tool call"
    measured: list[tuple[str, float | None, float | None]] = [
        (STEPS, trajectory.tool_calls, usual.tool_calls if usual else None),
        (COST, usage.cost_usd, usual.cost_usd if usual else None),
        (TIME, seconds or None, usual.seconds if usual else None),
    ]
    for name, figure, expected in measured:
        if expected is None:
            left_out[name] = "the case has no usual figure"
        elif figure is None:
            left_out[name] = "the run has no price" if name == COST else "the run was not timed"
        else:
            parts[name] = _against(figure, expected)
    pauses = trajectory.send_backs + trajectory.unplanned_pauses
    parts[GATES] = max(0.0, 1 - pauses / 2)
    return TrajectoryScore(
        score=sum(parts.values()) / len(parts), parts=parts, left_out=left_out, counts=trajectory
    )

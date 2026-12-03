"""What a workflow is expected to cost and take (9.6): a pure walk over its tree.

`estimate_spec(spec, inputs)` gives ranges, never one number, for the agent executions, the cost in
USD and the **active** time of one run (time waiting at a gate is never in it). Nothing here reads
a database or calls a model: the caller hands in the resolved providers, the price table, the
repo's module count and the per-node baselines of past runs.

Where a figure comes from, per agent-like node (an agent, a reduce with an agent, a router's
classifier, an orchestrator's hub):

- the node's **baseline** (what it cost and how long it was active in past runs, 13.7), if it has
  one: `past_runs`;
- else a fixed token allowance per kind (`ESTIMATE_TOKENS`) at its resolved model's list price,
  and a fixed duration per kind (`ESTIMATE_MS`): `list_prices`;
- a Copilot node with no baseline has no known price (8.3): it is `unpriced`, so the cost is a
  lower bound, never $0 shown as a price.

A range comes from the tree (a loop runs 1 to `max_iterations` times, a router takes its cheapest
or dearest route, an orchestrator plans 1 to `max_workers` tasks) and from a spread around each
node's figure (a baseline is a mean, an allowance a guess: `BASELINE_SPREAD`, `ALLOWANCE_SPREAD`).
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_engine.spec import (
    AgentNode,
    LoopNode,
    MapNode,
    Node,
    OrchestratorNode,
    ParallelNode,
    ReduceNode,
    RouterNode,
    SequenceNode,
    SubflowNode,
    WorkflowSpec,
    router_routes,
)
from agentic_engine.spec.providers import ResolvedProviders
from agentic_runtime.pricing import CallTokens, PriceTable

ESTIMATOR_VERSION: Final = 1
"""Bumped when the walk or the constants change in a way that moves figures."""

type Kind = Literal["agent", "worker", "reduce_agent", "router_classifier", "hub"]

ESTIMATE_TOKENS: Final[Mapping[Kind, tuple[int, int]]] = {
    "agent": (60_000, 8_000),
    "worker": (60_000, 8_000),
    "reduce_agent": (30_000, 4_000),
    "router_classifier": (5_000, 500),
    "hub": (40_000, 4_000),
}
"""Input and output tokens one execution of each kind is assumed to use, cache reads ignored."""

ESTIMATE_MS: Final[Mapping[Kind, int]] = {
    "agent": 90_000,
    "worker": 90_000,
    "reduce_agent": 40_000,
    "router_classifier": 8_000,
    "hub": 45_000,
}
"""Active milliseconds one execution of each kind is assumed to take."""

DEFAULT_MAP_ITEMS: Final = 8
"""How many items a `map` is assumed to have when the repo's module count is unknown. A map's
item count is only known at runtime, and the spec carries no bound for it."""

BASELINE_SPREAD: Final = (Decimal("0.8"), Decimal("1.25"))
ALLOWANCE_SPREAD: Final = (Decimal("0.5"), Decimal("2"))
"""The factors of a node's low and high figure around its baseline, and around an allowance."""

DEFAULT_MODEL: Final = "claude-sonnet-5-5"
"""The model a Claude node with no `model` runs on (`agentic_runtime.claude.DEFAULT_MODEL`)."""


class IntRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: int = Field(ge=0)
    max: int = Field(ge=0)


class UsdRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    low: float = Field(ge=0)
    high: float = Field(ge=0)


class MsRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    low: int = Field(ge=0)
    high: int = Field(ge=0)


class Estimate(BaseModel):
    """What one run of a workflow is expected to cost and take.

    `cost_usd` is a lower bound when `unpriced_nodes` is not empty. `active_ms` is active time
    only. `basis` says where the figures come from: `past_runs` (every agent-like node had a
    baseline), `list_prices` (none did) or `mixed`; `runs_used` is the most past runs any one
    baseline rests on, and `based_on` the template or workflow they came from."""

    model_config = ConfigDict(extra="forbid")

    agents: IntRange
    cost_usd: UsdRange
    active_ms: MsRange
    basis: Literal["past_runs", "list_prices", "mixed"]
    runs_used: int = Field(ge=0)
    based_on: str | None = None
    unpriced_nodes: list[str] = Field(default_factory=list[str])
    estimator_version: int = ESTIMATOR_VERSION


@dataclass(frozen=True)
class NodeBaseline:
    """What a node usually cost and how long it was active, over `runs` past runs (13.7)."""

    runs: int
    mean_usd: float | None = None
    mean_active_ms: int | None = None


@dataclass(frozen=True)
class EstimateInputs:
    """What the estimator reads besides the spec. `providers` is `resolve_providers`'s answer,
    `module_count` the repo profile's (`None` when there is no profile), `baselines` the past
    runs' figures by node id, and `based_on` the name they came from."""

    providers: ResolvedProviders
    prices: PriceTable
    module_count: int | None = None
    baselines: Mapping[str, NodeBaseline] = field(default_factory=dict[str, NodeBaseline])
    based_on: str | None = None
    default_model: str = DEFAULT_MODEL


@dataclass
class _Cost:
    """A subtree's low and high: agents, USD and active ms, and what was and was not priced."""

    agents: tuple[int, int] = (0, 0)
    usd: tuple[Decimal, Decimal] = (Decimal(0), Decimal(0))
    ms: tuple[int, int] = (0, 0)


class _Walk:
    def __init__(self, inputs: EstimateInputs) -> None:
        self.inputs = inputs
        self.agent_nodes: list[str] = []
        self.baselined: dict[str, int] = {}
        self.unpriced: list[str] = []

    # One execution of an agent-like node.
    def unit(self, node_id: str, kind: Kind) -> _Cost:
        if node_id not in self.agent_nodes:
            self.agent_nodes.append(node_id)
        baseline = self.inputs.baselines.get(node_id)
        resolved = self.inputs.providers.of(node_id)
        allowance_ms = ESTIMATE_MS[kind]
        if baseline is not None and baseline.runs > 0 and baseline.mean_usd is not None:
            self.baselined[node_id] = baseline.runs
            usd = Decimal(str(baseline.mean_usd))
            ms = baseline.mean_active_ms if baseline.mean_active_ms is not None else allowance_ms
            spread = BASELINE_SPREAD
        else:
            usd = self._allowance_usd(node_id, kind, resolved.provider if resolved else "claude")
            ms = allowance_ms
            spread = ALLOWANCE_SPREAD
        low, high = spread
        return _Cost(
            agents=(1, 1),
            usd=(usd * low, usd * high),
            ms=(int(ms * low), int(ms * high)),
        )

    def _allowance_usd(self, node_id: str, kind: Kind, provider: str) -> Decimal:
        if provider != "claude":
            self._unpriced(node_id)
            return Decimal(0)
        resolved = self.inputs.providers.of(node_id)
        model = (resolved.model if resolved else None) or self.inputs.default_model
        tokens_in, tokens_out = ESTIMATE_TOKENS[kind]
        usd = self.inputs.prices.estimate_usd(model, CallTokens(tokens_in, tokens_out))
        if usd is None:
            self._unpriced(node_id)
            return Decimal(0)
        return usd

    def _unpriced(self, node_id: str) -> None:
        if node_id not in self.unpriced:
            self.unpriced.append(node_id)

    def node(self, node: Node, *, in_worker: bool = False) -> _Cost:
        match node:
            case AgentNode():
                return self.unit(node.id, "worker" if in_worker else "agent")
            case ReduceNode():
                if node.agent is None:
                    return _Cost()
                return self.unit(node.id, "reduce_agent")
            case SequenceNode():
                return _sum([self.node(s, in_worker=in_worker) for s in node.steps])
            case ParallelNode():
                return self._parallel(node, in_worker)
            case LoopNode():
                body = self.node(node.body, in_worker=in_worker)
                return _repeat(body, 1, node.max_iterations, waves=(1, node.max_iterations))
            case MapNode():
                return self._map(node, in_worker)
            case RouterNode():
                return self._router(node, in_worker)
            case OrchestratorNode():
                return self._orchestrator(node)
            case SubflowNode():
                return self.node(node.call, in_worker=in_worker) if node.call else _Cost()
            case _:
                # Tool nodes, gates and wait-for nodes run no agent: a gate's waiting is not
                # active time.
                return _Cost()

    def _parallel(self, node: ParallelNode, in_worker: bool) -> _Cost:
        branches = [self.node(b, in_worker=in_worker) for b in node.branches]
        total = _sum(branches)
        slowest = (
            min(b.ms[0] for b in branches)
            if node.join == "any"
            else max(b.ms[0] for b in branches),
            max(b.ms[1] for b in branches),
        )
        total.ms = slowest
        return total

    def _map(self, node: MapNode, in_worker: bool) -> _Cost:
        body = self.node(node.body, in_worker=in_worker)
        known = self.inputs.module_count
        low, high = (known, known) if known else (1, DEFAULT_MAP_ITEMS)
        waves = (math.ceil(low / node.max_concurrency), math.ceil(high / node.max_concurrency))
        return _repeat(body, low, high, waves=waves)

    def _router(self, node: RouterNode, in_worker: bool) -> _Cost:
        routes = [self.node(then, in_worker=in_worker) for _, _, then in router_routes(node, "")]
        classifier = (
            self.unit(node.id, "router_classifier") if node.classifier is not None else _Cost()
        )
        by_cost = sorted(routes, key=lambda c: c.usd[1])
        skipped = node.otherwise == "skip" and node.default is None
        cheapest = _Cost() if skipped or not by_cost else by_cost[0]
        dearest = by_cost[-1] if by_cost else _Cost()
        low, high = _sum([classifier, cheapest]), _sum([classifier, dearest])
        return _Cost(
            agents=(low.agents[0], high.agents[1]),
            usd=(low.usd[0], high.usd[1]),
            ms=(low.ms[0], high.ms[1]),
        )

    def _orchestrator(self, node: OrchestratorNode) -> _Cost:
        hub = self.unit(node.id, "hub")
        body = self.node(node.body, in_worker=True)
        waves = (1, math.ceil(node.max_workers / node.max_concurrency))
        workers = _repeat(body, 1, node.max_workers, waves=waves)
        return _sum([hub, workers])


def _sum(parts: list[_Cost]) -> _Cost:
    return _Cost(
        agents=(sum(p.agents[0] for p in parts), sum(p.agents[1] for p in parts)),
        usd=(
            sum((p.usd[0] for p in parts), Decimal(0)),
            sum((p.usd[1] for p in parts), Decimal(0)),
        ),
        ms=(sum(p.ms[0] for p in parts), sum(p.ms[1] for p in parts)),
    )


def _repeat(body: _Cost, low: int, high: int, *, waves: tuple[int, int]) -> _Cost:
    """`body` run `low` to `high` times; its time is `waves` runs end to end, since runs in one
    wave overlap."""
    return _Cost(
        agents=(body.agents[0] * low, body.agents[1] * high),
        usd=(body.usd[0] * low, body.usd[1] * high),
        ms=(body.ms[0] * waves[0], body.ms[1] * waves[1]),
    )


def estimate_spec(spec: WorkflowSpec, inputs: EstimateInputs) -> Estimate:
    """The estimate of one run of `spec`. Pure: the same spec and inputs give the same answer."""
    walk = _Walk(inputs)
    cost = walk.node(spec.root)
    total = len(walk.agent_nodes)
    based = len(walk.baselined)
    basis: Literal["past_runs", "list_prices", "mixed"]
    if total and based == total:
        basis = "past_runs"
    elif based:
        basis = "mixed"
    else:
        basis = "list_prices"
    return Estimate(
        agents=IntRange(min=cost.agents[0], max=cost.agents[1]),
        cost_usd=UsdRange(low=float(round(cost.usd[0], 4)), high=float(round(cost.usd[1], 4))),
        active_ms=MsRange(low=cost.ms[0], high=cost.ms[1]),
        basis=basis,
        runs_used=max(walk.baselined.values(), default=0),
        based_on=inputs.based_on if based else None,
        unpriced_nodes=walk.unpriced,
    )


__all__ = [
    "ALLOWANCE_SPREAD",
    "BASELINE_SPREAD",
    "DEFAULT_MAP_ITEMS",
    "ESTIMATE_MS",
    "ESTIMATE_TOKENS",
    "ESTIMATOR_VERSION",
    "Estimate",
    "EstimateInputs",
    "IntRange",
    "MsRange",
    "NodeBaseline",
    "UsdRange",
    "estimate_spec",
]

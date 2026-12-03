"""The estimator (9.6): ranges for agents, cost and active time, from the tree, the baselines
and the list prices."""

from decimal import Decimal
from typing import Any

import pytest

from agentic_engine.estimate import (
    ALLOWANCE_SPREAD,
    BASELINE_SPREAD,
    DEFAULT_MAP_ITEMS,
    ESTIMATE_MS,
    ESTIMATE_TOKENS,
    Estimate,
    EstimateInputs,
    NodeBaseline,
    estimate_spec,
)
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_engine.spec.providers import resolve_providers
from agentic_engine.templates import TEMPLATES
from agentic_runtime.pricing import DEFAULT_PRICES, CallTokens

MODEL = "claude-sonnet-5-5"


def agent(node_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": "agent",
        "id": node_id,
        "role": "r",
        "instructions": "do it",
        **extra,
    }


def spec_of(root: dict[str, Any], **extra: Any) -> WorkflowSpec:
    document = {"spec_version": "0", "id": "wf", "name": "Wf", "root": root, **extra}
    spec = parse_spec(document)
    assert isinstance(spec, WorkflowSpec)
    return spec


def seq(*steps: dict[str, Any], node_id: str = "root") -> dict[str, Any]:
    return {"type": "sequence", "id": node_id, "steps": list(steps)}


def inputs(spec: WorkflowSpec, **extra: Any) -> EstimateInputs:
    return EstimateInputs(resolve_providers(spec), DEFAULT_PRICES, **extra)


def allowance_usd(kind: str = "agent", model: str = MODEL) -> Decimal:
    tokens_in, tokens_out = ESTIMATE_TOKENS[kind]  # type: ignore[index]
    usd = DEFAULT_PRICES.estimate_usd(model, CallTokens(tokens_in, tokens_out))
    assert usd is not None
    return usd


def estimate(spec: WorkflowSpec, **extra: Any) -> Estimate:
    return estimate_spec(spec, inputs(spec, **extra))


def test_a_two_agent_sequence_is_priced_from_the_list() -> None:
    spec = spec_of(seq(agent("a"), agent("b")))
    result = estimate(spec)

    each = allowance_usd()
    low, high = ALLOWANCE_SPREAD
    assert (result.agents.min, result.agents.max) == (2, 2)
    assert result.cost_usd.low == pytest.approx(float(2 * each * low), abs=1e-4)
    assert result.cost_usd.high == pytest.approx(float(2 * each * high), abs=1e-4)
    assert result.active_ms.low == int(ESTIMATE_MS["agent"] * low) * 2
    assert result.basis == "list_prices"
    assert result.runs_used == 0
    assert result.based_on is None
    assert result.unpriced_nodes == []


def test_a_map_over_the_repos_modules_versus_an_unknown_count() -> None:
    root = seq(
        {
            "type": "map",
            "id": "each",
            "over": "results.list.data.modules",
            "max_concurrency": 2,
            "body": agent("doc"),
        }
    )
    spec = spec_of(root)

    known = estimate(spec, module_count=6)
    assert (known.agents.min, known.agents.max) == (6, 6)
    # 6 items, 2 at a time: 3 waves of one agent.
    assert known.active_ms.high == 3 * int(ESTIMATE_MS["agent"] * ALLOWANCE_SPREAD[1])

    unknown = estimate(spec)
    assert (unknown.agents.min, unknown.agents.max) == (1, DEFAULT_MAP_ITEMS)
    assert unknown.cost_usd.high > unknown.cost_usd.low


def test_a_loop_runs_one_to_max_iterations_times() -> None:
    root = seq(
        {
            "type": "loop",
            "id": "again",
            "until": "true",
            "max_iterations": 3,
            "body": agent("a"),
        }
    )
    result = estimate(spec_of(root))

    assert (result.agents.min, result.agents.max) == (1, 3)
    assert result.active_ms.high == 3 * int(ESTIMATE_MS["agent"] * ALLOWANCE_SPREAD[1])
    assert result.active_ms.low == int(ESTIMATE_MS["agent"] * ALLOWANCE_SPREAD[0])


def test_a_router_counts_its_cheapest_and_its_dearest_route() -> None:
    root = seq(
        {
            "type": "router",
            "id": "pick",
            "classifier": {"instructions": "which?"},
            "routes": [
                {"id": "small", "description": "a little", "then": agent("one")},
                {
                    "id": "big",
                    "description": "a lot",
                    "then": seq(agent("two"), agent("three"), node_id="pair"),
                },
            ],
        }
    )
    result = estimate(spec_of(root))

    # The classifier always runs; then one agent on the small route, or two on the big one.
    assert (result.agents.min, result.agents.max) == (2, 3)
    assert result.cost_usd.low < result.cost_usd.high


def test_parallel_time_is_the_slowest_branch_and_cost_is_the_sum() -> None:
    root = seq(
        {
            "type": "parallel",
            "id": "both",
            "join": "all",
            "branches": [agent("fast"), seq(agent("s1"), agent("s2"), node_id="slow")],
        }
    )
    spec = spec_of(root)
    result = estimate(spec)

    one = int(ESTIMATE_MS["agent"] * ALLOWANCE_SPREAD[1])
    assert result.agents.max == 3
    assert result.active_ms.high == 2 * one
    assert result.cost_usd.high == pytest.approx(
        float(3 * allowance_usd() * ALLOWANCE_SPREAD[1]), abs=1e-4
    )


def test_an_orchestrator_counts_its_hub_and_one_to_max_workers() -> None:
    root = seq(
        {
            "type": "orchestrator",
            "id": "team",
            "hub": {"role": "lead", "instructions": "plan"},
            "max_workers": 4,
            "max_concurrency": 2,
            "body": agent("worker"),
        }
    )
    result = estimate(spec_of(root))

    assert (result.agents.min, result.agents.max) == (2, 5)
    hub = int(ESTIMATE_MS["hub"] * ALLOWANCE_SPREAD[1])
    worker = int(ESTIMATE_MS["worker"] * ALLOWANCE_SPREAD[1])
    assert result.active_ms.high == hub + 2 * worker  # 4 tasks, 2 at a time


def test_every_node_with_a_baseline_is_past_runs() -> None:
    spec = spec_of(seq(agent("a"), agent("b")))
    baselines = {
        "a": NodeBaseline(runs=7, mean_usd=0.10, mean_active_ms=30_000),
        "b": NodeBaseline(runs=4, mean_usd=0.30, mean_active_ms=60_000),
    }
    result = estimate(spec, baselines=baselines, based_on="generate-docs")

    low, high = BASELINE_SPREAD
    assert result.basis == "past_runs"
    assert result.runs_used == 7
    assert result.based_on == "generate-docs"
    assert result.cost_usd.low == pytest.approx(0.40 * float(low), abs=1e-4)
    assert result.cost_usd.high == pytest.approx(0.40 * float(high), abs=1e-4)
    assert result.active_ms.low == int(30_000 * low) + int(60_000 * low)


def test_some_nodes_with_a_baseline_is_mixed() -> None:
    spec = spec_of(seq(agent("a"), agent("b")))
    baselines = {"a": NodeBaseline(runs=3, mean_usd=0.10, mean_active_ms=30_000)}
    result = estimate(spec, baselines=baselines, based_on="generate-docs")

    assert result.basis == "mixed"
    assert result.runs_used == 3
    assert result.based_on == "generate-docs"


def test_a_baseline_with_no_active_time_falls_back_to_the_allowance() -> None:
    spec = spec_of(seq(agent("a")))
    result = estimate(spec, baselines={"a": NodeBaseline(runs=2, mean_usd=0.10)})

    assert result.basis == "past_runs"
    assert result.active_ms.low == int(ESTIMATE_MS["agent"] * BASELINE_SPREAD[0])


def test_a_copilot_node_with_no_history_is_unpriced_and_the_cost_a_lower_bound() -> None:
    spec = spec_of(seq(agent("claude_one"), agent("copilot_one", provider="copilot")))
    result = estimate(spec)

    assert result.unpriced_nodes == ["copilot_one"]
    # Only the Claude node is priced: the figure is a lower bound, not the Copilot node's $0.
    assert result.cost_usd.high == pytest.approx(
        float(allowance_usd() * ALLOWANCE_SPREAD[1]), abs=1e-4
    )
    assert result.agents.max == 2


def test_a_copilot_node_with_a_baseline_is_priced_from_it() -> None:
    spec = spec_of(seq(agent("copilot_one", provider="copilot")))
    baselines = {"copilot_one": NodeBaseline(runs=2, mean_usd=0.5, mean_active_ms=10_000)}
    result = estimate(spec, baselines=baselines)

    assert result.unpriced_nodes == []
    assert result.basis == "past_runs"


def test_a_model_with_no_price_is_unpriced() -> None:
    spec = spec_of(seq(agent("a", model="claude-made-up")))
    result = estimate(spec)

    assert result.unpriced_nodes == ["a"]


def test_waiting_at_a_gate_adds_no_time_and_no_agent() -> None:
    gate = {"type": "gate", "id": "approve", "title": "Approve?"}
    plain = estimate(spec_of(seq(agent("a"))))
    gated = estimate(spec_of(seq(agent("a"), gate)))

    assert gated.active_ms == plain.active_ms
    assert gated.agents == plain.agents
    assert gated.cost_usd == plain.cost_usd


def test_the_estimate_is_deterministic() -> None:
    spec = spec_of(seq(agent("a"), agent("b")))

    assert estimate(spec) == estimate(spec)


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_every_templates_default_spec_estimates(template: Any) -> None:
    spec = template.build_spec({})
    result = estimate(spec, module_count=5)

    assert result.agents.max >= result.agents.min >= 1
    assert result.cost_usd.high >= result.cost_usd.low > 0
    assert result.active_ms.high >= result.active_ms.low > 0
    assert result.unpriced_nodes == []
    # It round-trips as the JSON the API will carry.
    assert Estimate.model_validate_json(result.model_dump_json()) == result

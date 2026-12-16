"""The Architect's retrieval and estimate (9.6): `search_templates`, `search_runs`, `estimate`, and
a draft that starts from a template. Called through a real in-memory MCP client, on the migrated
test database. Set `UPDATE_FIXTURES=1` to rewrite the fixtures these tests compare with."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from mcp import Client
from pydantic import JsonValue
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.estimate import Estimate, IntRange, MsRange, UsdRange
from agentic_engine.spec import WorkflowSpec, parse_spec
from agentic_engine.templates import get_template
from agentic_engine.templates.search import template_outline
from agentic_engine.tool_manifests import ARCHITECT_MANIFESTS, legs
from agentic_store import Run, RunEventRow, create_run, create_workflow, create_workspace
from agentic_tools.architect import (
    ESTIMATE_FAILED,
    TEMPLATE_REFUSED,
    DraftBase,
    DraftSession,
    build_architect_server,
)

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "architect"
Ops = list[dict[str, JsonValue]]


def check_fixture(name: str, found: Any) -> None:
    path = FIXTURES / name
    if os.environ.get("UPDATE_FIXTURES"):
        path.write_text(
            json.dumps(found, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    assert found == json.loads(path.read_text(encoding="utf-8")), name


async def new_workspace(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return (await create_workspace(sessions, f"estimate-{uuid4().hex[:8]}")).id


async def call(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    tool: str,
    draft: DraftSession | None = None,
    **arguments: Any,
) -> tuple[bool, Any]:
    async with Client(build_architect_server(sessions, workspace_id, draft)) as client:
        result = await client.call_tool(tool, arguments)
    text = "\n".join(c.text for c in result.content if c.type == "text")
    if result.is_error:
        return True, text.removeprefix(f"Error executing tool {tool}: ")
    return False, json.loads(text)


async def answer(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, tool: str, **arguments: Any
) -> Any:
    is_error, found = await call(sessions, workspace_id, tool, **arguments)
    assert not is_error, found
    return found


def agent(node_id: str) -> dict[str, JsonValue]:
    return {"type": "agent", "id": node_id, "role": node_id, "instructions": f"Do {node_id}."}


def workflow(workflow_id: str = "wf") -> dict[str, JsonValue]:
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Docs",
        "root": {"type": "sequence", "id": "main", "steps": [agent("plan"), agent("write")]},
    }


def small_spec() -> WorkflowSpec:
    return parse_spec(workflow())


async def finished_run(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    template_id: str,
    *,
    status: str = "completed",
    usd: float = 0.4,
    active_ms: int = 60_000,
    text: str = "Document the repo",
    second: int = 0,  # a search lists the newest first, so a test that cares sets this apart
) -> UUID:
    run_id = await create_run(
        sessions, small_spec(), text, workspace_id=workspace_id, template_id=template_id
    )
    async with sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                status=status,
                estimated_usd=usd,
                active_ms=active_ms,
                created_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(seconds=second),
                repo={"url": "https://github.com/acme/api"},
            )
        )
        for seq, node in enumerate(("plan", "write", "write"), start=1):
            session.add(
                RunEventRow(
                    run_id=run_id,
                    seq=seq,
                    type="node_started",
                    node_id=node,
                    payload={},
                    created_at=datetime.now(UTC) - timedelta(minutes=1),
                )
            )
    return run_id


# --- the registry


def test_the_new_tools_have_manifests_and_the_right_legs() -> None:
    assert ARCHITECT_MANIFESTS["architect.search_runs"].reads_private
    assert ARCHITECT_MANIFESTS["architect.search_runs"].reads_untrusted
    # It reads the workspace's own templates (9.9): private, but not untrusted text.
    templates = ARCHITECT_MANIFESTS["architect.search_templates"]
    assert templates.reads_private and not (templates.reads_untrusted or templates.sends_out)
    estimate = ARCHITECT_MANIFESTS["architect.estimate"]
    assert not (estimate.reads_private or estimate.reads_untrusted or estimate.sends_out)
    # The Architect has no tool that sends anything out, so the trifecta stays closed.
    assert not any(m.sends_out for m in ARCHITECT_MANIFESTS.values())
    assert legs({"architect.search_runs"}).private == []  # not a workflow tool: never granted


# --- search_templates


async def test_a_goal_finds_the_closest_template_first_with_what_it_needs(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)

    found = await answer(
        sessions, workspace_id, "search_templates", query="document every module of this repo"
    )

    top = found["templates"]
    assert len(top) == 3
    assert top[0]["id"] == "generate-docs"
    assert "document" in top[0]["matched"]
    assert top[0]["missing_connections"] == ["claude", "github"]  # a new workspace has neither
    assert top[0]["runs"] == {
        "count": 0,
        "succeeded": 0,
        "median_usd": None,
        "median_active_ms": None,
    }
    assert top[0]["outline"][0]["depth"] == 0
    assert {"name", "type"} <= set(top[0]["parameters"][0])
    check_fixture("search-templates.json", found)


async def test_this_workspaces_runs_of_a_template_are_in_its_answer(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    for usd, ms in ((0.2, 30_000), (0.6, 90_000)):
        await finished_run(sessions, workspace_id, "generate-docs", usd=usd, active_ms=ms)
    await finished_run(sessions, workspace_id, "generate-docs", status="failed")
    await finished_run(sessions, await new_workspace(sessions), "generate-docs")

    found = await answer(sessions, workspace_id, "search_templates", query="document the repo")

    runs = found["templates"][0]["runs"]
    assert (runs["count"], runs["succeeded"]) == (3, 2)
    assert runs["median_usd"] == pytest.approx(0.4)
    assert runs["median_active_ms"] == 60_000


async def test_one_template_comes_in_full_by_id(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    found = await answer(
        sessions, await new_workspace(sessions), "search_templates", id="generate-docs"
    )

    template = found["template"]
    assert template["id"] == "generate-docs"
    assert template["parameters_schema"]["type"] == "object"
    assert template["spec"]["spec_version"] == "0"
    check_fixture("search-template-detail.json", found)


async def test_an_unknown_template_and_an_empty_search_get_fixed_texts(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)

    _, unknown = await call(sessions, workspace_id, "search_templates", id="nope")
    _, empty = await call(sessions, workspace_id, "search_templates")

    assert "unknown template 'nope'" in unknown and "generate-docs" in unknown
    assert "give a `query`" in empty


# --- search_runs


async def test_runs_come_back_with_their_figures_and_a_summary(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await finished_run(sessions, workspace_id, "generate-docs", text="x" * 400)
    await finished_run(sessions, workspace_id, "audit-codebase", status="failed", second=1)
    await finished_run(sessions, workspace_id, "generate-docs", status="running")
    await finished_run(sessions, await new_workspace(sessions), "generate-docs")

    found = await answer(sessions, workspace_id, "search_runs")

    assert len(found["runs"]) == 2
    docs = next(r for r in found["runs"] if r["source"] == "generate-docs")
    assert docs["agent_executions"] == 3
    assert docs["repo"] == "acme/api"
    assert len(docs["input"]) == 300
    assert {s["source"] for s in found["summary"]} == {"generate-docs", "audit-codebase"}
    normalised = {
        **found,
        "runs": [{**r, "id": "<run id>"} for r in found["runs"]],
    }
    check_fixture("search-runs.json", normalised)


async def test_the_filters_and_the_limit_apply(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    for _ in range(3):
        await finished_run(sessions, workspace_id, "generate-docs")
    await finished_run(sessions, workspace_id, "audit-codebase", status="failed")

    only = await answer(sessions, workspace_id, "search_runs", template_id="audit-codebase")
    failed = await answer(sessions, workspace_id, "search_runs", status="failed")
    two = await answer(sessions, workspace_id, "search_runs", limit=2)
    none = await answer(sessions, workspace_id, "search_runs", repo="acme/web")
    too_many, _ = await call(sessions, workspace_id, "search_runs", limit=21)

    assert [r["source"] for r in only["runs"]] == ["audit-codebase"]
    assert [r["status"] for r in failed["runs"]] == ["failed"]
    assert len(two["runs"]) == 2
    assert none == {"runs": [], "summary": [], "truncated": False}
    assert too_many  # the schema refuses more than 20


# --- estimate


async def test_a_spec_is_estimated_by_the_platform(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)

    found = await answer(sessions, workspace_id, "estimate", spec=workflow())

    assert found["valid"] is True
    estimate = Estimate.model_validate(found["estimate"])
    assert (estimate.agents.min, estimate.agents.max) == (2, 2)
    assert estimate.basis == "list_prices"
    check_fixture("estimate.json", found)


async def test_a_stored_workflow_with_ops_is_estimated_after_them(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("docs"))
    add: Ops = [{"op": "addNode", "node": agent("review"), "at": {"after": "write"}}]

    before = await answer(sessions, workspace_id, "estimate", workflow_id="docs", ops=[add[0]])
    assert before["estimate"]["agents"] == {"min": 3, "max": 3}


async def test_an_invalid_workflow_has_no_estimate(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    bad = workflow()
    bad["root"]["steps"][0]["tools"] = ["no.such_tool"]  # type: ignore[index]

    found = await answer(sessions, workspace_id, "estimate", spec=bad)

    assert found["valid"] is False and found["estimate"] is None


# --- a draft from a template


def rationales(template_id: str) -> Ops:
    template = get_template(template_id)
    assert template is not None
    return [
        {"op": "setParam", "node_id": n.id, "path": "rationale", "value": f"Why {n.id}."}
        for n in template_outline(template)
    ]


async def blank(sessions: async_sessionmaker[AsyncSession], workspace_id: UUID) -> DraftSession:
    return await DraftSession.open(sessions, workspace_id, DraftBase(name="Docs"))


async def test_a_template_round_is_applied_whole_and_carries_an_estimate(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    is_error, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=rationales("generate-docs"),
        from_template={"id": "generate-docs"},
    )

    assert not is_error, found
    assert found["valid"] is True, found
    assert draft.based_on == {"template_id": "generate-docs", "parameters": {}}
    assert draft.last_base is not None and draft.last_base["id"] == "generate-docs"
    assert found["estimate"] == draft.estimate
    assert draft.estimate is not None and draft.estimate["basis"] == "list_prices"
    check_fixture("propose-valid-estimate.json", found)


async def test_template_nodes_need_a_rationale_each(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    template = get_template("generate-docs")
    assert template is not None
    nodes = [n.id for n in template_outline(template)]
    ops = rationales("generate-docs")[1:]  # the first node is left unexplained

    _, found = await call(
        sessions, workspace_id, "propose_ops", draft, ops=ops, from_template={"id": "generate-docs"}
    )

    assert found["valid"] is False
    missing = [i["node_id"] for i in found["issues"] if i["code"] == "missing_rationale"]
    assert missing == [nodes[0]]
    assert "estimate" not in found and draft.estimate is None


async def test_a_second_round_may_drop_the_template(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    await call(
        sessions, workspace_id, "propose_ops", draft, ops=[], from_template={"id": "audit-codebase"}
    )
    plain: Ops = [
        {
            "op": "addNode",
            "node": {**agent("review"), "rationale": "Why."},
            "at": {"after": "agent_1"},
        },
        {"op": "removeNode", "node_id": "agent_1"},
    ]

    _, found = await call(sessions, workspace_id, "propose_ops", draft, ops=plain)

    assert found["valid"] is True and found["round"] == 2
    assert draft.based_on is None
    assert draft.last_base is not None and draft.last_base["id"] != "audit-codebase"


async def test_bad_template_parameters_fail_the_round_as_a_template_op_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    _, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=[],
        from_template={"id": "generate-docs", "parameters": {"no_such_option": 1}},
    )

    assert found["valid"] is False
    assert found["op_error"]["code"] == "template"
    assert found["rounds_left"] == 2 and len(draft.rounds) == 1


async def test_an_unknown_template_or_a_bad_shape_costs_no_round(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    unknown, text = await call(
        sessions, workspace_id, "propose_ops", draft, ops=[], from_template={"id": "nope"}
    )
    shape, _ = await call(
        sessions, workspace_id, "propose_ops", draft, ops=[], from_template={"name": "x"}
    )

    assert unknown and "generate-docs" in text
    assert shape
    assert draft.rounds == []


async def test_a_template_is_refused_on_an_edit_base_and_uses_no_round(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("docs"))
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(workflow_id="docs"))

    is_error, text = await call(
        sessions, workspace_id, "propose_ops", draft, ops=[], from_template={"id": "generate-docs"}
    )

    assert is_error and text == TEMPLATE_REFUSED
    assert draft.rounds == [] and draft.closed is None
    check_fixture("propose-template-refused.json", {"error": text})


async def test_the_estimate_reads_the_templates_baselines(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)
    keys: list[str | None] = []

    async def estimator(spec: dict[str, object], key: str | None) -> Estimate:
        keys.append(key)
        return Estimate(
            agents=IntRange(min=1, max=1),
            cost_usd=UsdRange(low=0.1, high=0.2),
            active_ms=MsRange(low=1, high=2),
            basis="past_runs",
            runs_used=4,
            based_on=key,
        )

    draft.estimator = estimator

    _, found = await call(
        sessions,
        workspace_id,
        "propose_ops",
        draft,
        ops=rationales("generate-docs"),
        from_template={"id": "generate-docs"},
    )

    assert keys == ["generate-docs"]  # a blank base has no workflow of its own
    assert found["estimate"]["based_on"] == "generate-docs"


async def test_an_estimator_that_fails_leaves_the_round_valid_with_a_fixed_error(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    draft = await blank(sessions, workspace_id)

    async def broken(spec: dict[str, object], key: str | None) -> Estimate:
        raise RuntimeError("secret internals at /srv/app.py")

    draft.estimator = broken
    ops: Ops = [
        {
            "op": "addNode",
            "node": {**agent("review"), "rationale": "Why."},
            "at": {"after": "agent_1"},
        },
        {"op": "removeNode", "node_id": "agent_1"},
    ]

    _, found = await call(sessions, workspace_id, "propose_ops", draft, ops=ops)

    assert found["valid"] is True and draft.closed == "valid"
    assert found["estimate"] is None and found["estimate_error"] == ESTIMATE_FAILED
    assert "secret" not in json.dumps(found)


async def test_a_chat_turn_estimates_the_base_too(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    workspace_id = await new_workspace(sessions)
    await create_workflow(sessions, workspace_id, workflow("docs"))
    draft = await DraftSession.open(sessions, workspace_id, DraftBase(workflow_id="docs"))
    add: Ops = [
        {
            "op": "addNode",
            "node": {**agent("review"), "rationale": "Why."},
            "at": {"after": "write"},
        }
    ]

    _, found = await call(sessions, workspace_id, "propose_ops", draft, ops=add)

    assert found["valid"] is True
    assert draft.estimate_before is not None
    assert draft.estimate_before["agents"] == {"min": 2, "max": 2}
    assert found["estimate"]["agents"] == {"min": 3, "max": 3}

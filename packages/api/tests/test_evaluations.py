"""17.3: a workflow's golden cases, its evaluations and the publishing gate over the API. A sealed
case's expectations are in no response."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import JsonValue
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_api import create_app
from agentic_api.settings import Settings
from agentic_engine.events import RunEvent
from agentic_engine.golden import GoldenResult, GoldenUsage, JudgedItem
from agentic_engine.golden.rubric import Verdict
from agentic_engine.spec import parse_spec
from agentic_sandbox import RepoSource
from agentic_store import (
    PostgresEventSink,
    Run,
    Workspace,
    add_result,
    claim_evaluation,
    create_run,
    finish_evaluation,
    get_evaluation,
    held_evaluation,
)

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
MARKER = "MARKER7f3a9"
META = {"name": "Docs", "description": "", "icon": "book-open"}


@pytest.fixture
async def client(
    postgres_url: str, redis_url: str, sessions: Sessions
) -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def workspace(sessions: Sessions) -> UUID:
    workspace_id = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=workspace_id, name=f"eval-{workspace_id.hex[:6]}"))
    return workspace_id


def flow(workflow_id: str, instructions: str = "Go.") -> dict[str, Any]:
    agent = {"type": "agent", "role": "R", "instructions": instructions}
    return {
        "spec_version": "0",
        "id": workflow_id,
        "name": "Flow",
        "root": {"type": "sequence", "id": "main", "steps": [{**agent, "id": "a"}]},
    }


class Team:
    def __init__(self, client: AsyncClient, workspace: UUID) -> None:
        self.client = client
        self.workspace = workspace
        self.id = f"f-{uuid4().hex[:8]}"

    @property
    def params(self) -> dict[str, str]:
        return {"workspace_id": str(self.workspace)}

    async def call(self, method: str, path: str, **more: Any):
        params = {**self.params, **more.pop("params", {})}
        return await self.client.request(
            method, f"/workflows/{self.id}{path}", params=params, **more
        )

    async def create(self) -> None:
        made = await self.client.post(
            "/workflows", params=self.params, json={"spec": flow(self.id)}
        )
        assert made.status_code == 201, made.text

    async def version_2(self) -> None:
        changed = await self.call(
            "PATCH",
            "",
            json={
                "base_version": 1,
                "ops": [
                    {"op": "setParam", "node_id": "a", "path": "instructions", "value": "Less."}
                ],
            },
        )
        assert changed.status_code == 201, changed.text

    async def add(self, **more: Any):
        case = {
            "id": "docs",
            "repo": "https://github.com/acme/demo",
            "sha": "a" * 40,
            "expect": {"ends": "completed"},
            "budget_usd": 1,
            "timeout_s": 60,
            **more,
        }
        return await self.call("POST", "/cases", json={"case": case})


async def finish(
    sessions: Sessions,
    team: Team,
    evaluation_id: str,
    statuses: list[str],
    *,
    previous: str | None = "passed",
    leak: str = "",
    floor: float | None = None,
    cost: float | None = None,
) -> None:
    """End a queued evaluation as a worker does, with each case's runs of the new version."""
    claimed = await claim_evaluation(sessions, UUID(evaluation_id), "w", 60)
    assert claimed is not None
    async with sessions.begin() as session:
        row = await held_evaluation(session, claimed.id, "w")
        assert row is not None
        for case in claimed.cases:
            sides = [("new", n, s) for n, s in enumerate(statuses, 1)]
            if previous and case.id not in row.before:
                sides = [("previous", 1, previous), *sides]
            for side, attempt, status in sides:
                score = {"passed": 1.0, "failed": 0.5, "error": None}[status]
                result = GoldenResult(
                    case=case.id,
                    template=team.id,
                    status=status,  # pyright: ignore[reportArgumentType]
                    score=score,
                    error=leak or None,
                    usage=GoldenUsage(cost_usd=cost),
                    items=[
                        JudgedItem(check="files", what=leak, kind="scored", held=False, reason=leak)
                    ],
                    verdict=Verdict(rubric="r", levels={"a": 1}, reasons={"a": leak}),
                )
                if floor is not None and side == "new" and status == "failed":
                    missed = JudgedItem(
                        check="min_judge",
                        what=f"min_judge: {floor:g}",
                        kind="required",
                        held=False,
                    )
                    result = result.model_copy(update={"items": [*result.items, missed]})
                add_result(
                    session,
                    claimed,
                    side=side,
                    case=case,
                    attempt=attempt,
                    result=result,
                    run_id=None,
                )
                if side == "previous":
                    row.before = {**row.before, case.id: {"status": status, "score": score}}
        finish_evaluation(session, row, "completed")


async def evaluate(
    sessions: Sessions, team: Team, version: int, statuses: list[str], target: str, **more: Any
) -> dict[str, Any]:
    started = await team.call("POST", "/evaluations", json={"version": version, "target": target})
    assert started.status_code == 201, started.text
    await finish(sessions, team, started.json()["id"], statuses, **more)
    done = await team.call("GET", f"/evaluations/{started.json()['id']}")
    return done.json()


async def test_cases_are_checked_when_saved_and_a_sealed_one_hides_what_it_expects(
    client: AsyncClient, workspace: UUID
) -> None:
    team = Team(client, workspace)
    await team.create()

    unfit = await team.add(expect={"ends": "no_such_gate"})
    assert (unfit.status_code, unfit.json()["detail"]["code"]) == (422, "case_does_not_fit")
    invalid = await team.add(sha="nope")
    assert invalid.json()["detail"]["code"] == "invalid_case"
    added = await team.add(sealed=True, expect={"ends": "completed", "files": [MARKER]})
    assert added.status_code == 201, added.text
    assert (added.json()["sealed"], added.json()["definition"]) == (True, None)
    assert (await team.add()).json()["detail"]["code"] == "case_exists"
    unsealed = await team.call(
        "PUT",
        "/cases/docs",
        json={"case": {**json.loads(json.dumps(_plain())), "sealed": False}},
    )
    assert (unsealed.status_code, unsealed.json()["detail"]["code"]) == (409, "case_sealed")
    kept = await team.call("PUT", "/cases/docs", json={"case": _plain()})
    assert kept.json()["sealed"] is True
    listed = await team.call("GET", "/cases")
    assert MARKER not in listed.text
    assert (await team.call("DELETE", "/cases/docs")).status_code == 204
    assert (await team.call("DELETE", "/cases/docs")).status_code == 404


def _plain() -> dict[str, Any]:
    return {
        "id": "docs",
        "repo": "https://github.com/acme/demo",
        "sha": "a" * 40,
        "expect": {"ends": "completed"},
        "budget_usd": 1,
        "timeout_s": 60,
    }


async def test_a_rubric_is_set_and_read(client: AsyncClient, workspace: UUID) -> None:
    team = Team(client, workspace)
    await team.create()
    criteria = [{"id": i, "question": "?", "levels": ["0", "1", "2", "3"]} for i in "abc"]

    bad = await team.call("PUT", "/rubric", json={"rubric": {"criteria": criteria[:1]}})
    assert bad.status_code == 422
    put = await team.call("PUT", "/rubric", json={"rubric": {"criteria": criteria}})
    assert put.status_code == 200, put.text
    assert (await team.call("GET", "/rubric")).json()["rubric"]["criteria"][0]["id"] == "a"
    await team.add(min_judge=0.5)
    assert (await team.call("DELETE", "/rubric")).status_code == 409


@pytest.mark.parametrize("target", ["composite", "template"])
async def test_both_publications_refuse_and_allow_by_the_gate(
    client: AsyncClient, workspace: UUID, sessions: Sessions, target: str
) -> None:
    team = Team(client, workspace)
    await team.create()
    path = "/publish" if target == "composite" else "/template"
    body: dict[str, Any] = {} if target == "composite" else {**META, "parameters": []}

    async def publish(version: int, reason: str | None = None):
        more = {"override": {"reason": reason}} if reason is not None else {}
        return await team.call("POST", path, json={"version": version, **body, **more})

    assert (await publish(1)).status_code in (200, 201)
    await team.add()
    await team.version_2()

    refused = await publish(2)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "not_evaluated"
    assert (await publish(2, "trust me")).status_code == 409
    assert (await publish(2, "")).status_code == 422

    await evaluate(sessions, team, 2, ["failed", "failed"], target)
    refused = await publish(2)
    detail = refused.json()["detail"]
    assert (detail["code"], detail["overridable"]) == ("scored_worse", True)
    (worse,) = detail["cases"]
    assert (worse["case"], worse["before"]["status"], worse["after"]["status"]) == (
        "docs",
        "passed",
        "failed",
    )
    gate = (await team.call("GET", "/gate", params={"version": 2, "target": target})).json()
    assert (gate["allowed"], gate["code"], gate["state"]) == (False, "scored_worse", None)
    assert gate["evaluation"]["status"] == "completed"

    assert (await publish(2, "The case is wrong")).status_code in (200, 201)
    if target == "composite":
        versions = (await team.call("GET", "/versions")).json()["items"]
        record = versions[0]["gate"]
        assert versions[1]["gate"] is None
    else:
        history = (await team.call("GET", "/template")).json()["history"]
        record = history[0]["gate"]
    assert (record["state"], record["override_reason"]) == ("override", "The case is wrong")
    audit = await client.get(f"/workspaces/{workspace}/audit", params={"limit": 100})
    assert "The case is wrong" in audit.text


async def test_the_gate_says_what_would_run_and_what_changed(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    await team.add()
    await team.call("POST", "/publish", json={"version": 1})
    await team.version_2()
    await team.add(id="more")

    gate = (await team.call("GET", "/gate", params={"version": 2, "target": "composite"})).json()

    assert (gate["planned"]["runs"], gate["planned"]["cost_limit_usd"]) == (4, 4.0)
    assert [(c["action"], c["case"]) for c in gate["changes"]] == [("workflow.case_added", "more")]
    assert gate["code"] == "not_evaluated" and gate["evaluation"] is None


async def test_an_evaluation_is_started_once_and_cancelled(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    none = await team.call("POST", "/evaluations", json={"version": 1, "target": "composite"})
    assert (none.status_code, none.json()["detail"]["code"]) == (409, "no_cases")
    await team.add()

    started = await team.call("POST", "/evaluations", json={"version": 1, "target": "composite"})
    again = await team.call("POST", "/evaluations", json={"version": 1, "target": "composite"})
    cancelled = await team.call("POST", f"/evaluations/{started.json()['id']}/cancel")

    assert (started.status_code, started.json()["status"]) == (201, "queued")
    assert again.json()["detail"]["code"] == "evaluation_running"
    assert cancelled.json()["cancel_requested"] is True
    async with sessions() as session:
        stored = await get_evaluation(session, workspace, team.id, UUID(started.json()["id"]))
    assert stored.cancel_requested_at is not None


async def test_a_case_added_again_unsealed_does_not_show_what_the_sealed_one_found(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    await team.add(sealed=True, expect={"ends": "completed", "files": [MARKER]})
    await team.call("POST", "/publish", json={"version": 1})
    await team.version_2()
    await evaluate(sessions, team, 2, ["failed", "failed"], "composite", leak=MARKER)
    assert (await team.call("DELETE", "/cases/docs")).status_code == 204

    await team.add()
    listed = await team.call("GET", "/cases")

    assert MARKER not in listed.text
    assert listed.json()["items"][0]["last_result"] is None


async def test_what_a_sealed_case_expects_is_in_no_response(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    await team.add(
        sealed=True,
        expect={"ends": "completed", "files": [f"{MARKER}-file"]},
        tags=[f"{MARKER}-tag"],
        judge_reads=[f"{MARKER}-reads"],
        usual={"tool_calls": 7},
    )
    await team.call("POST", "/publish", json={"version": 1})
    await team.version_2()
    done = await evaluate(
        sessions, team, 2, ["failed", "failed"], "composite", leak=f"{MARKER}-result"
    )
    run_id = await create_run(
        sessions,
        parse_spec(flow(team.id)),
        "",
        workspace_id=workspace,
        workflow_version=(team.id, 2),
        trigger="evaluation",
        evaluation={
            "evaluation_id": done["id"],
            "workflow_id": team.id,
            "version": 2,
            "case": "docs",
        },
    )

    responses = [
        await team.call("GET", "/cases"),
        await team.call("GET", "/gate", params={"version": 2, "target": "composite"}),
        await team.call("GET", f"/evaluations/{done['id']}"),
        await team.call("POST", "/publish", json={"version": 2}),
        await team.call("GET", "/versions"),
        await team.call("GET", "/template"),
        await client.get(f"/runs/{run_id}"),
        await client.get("/runs", params={"workspace_id": str(workspace)}),
        await client.get(f"/workspaces/{workspace}/audit", params={"limit": 100}),
    ]

    for response in responses:
        assert MARKER not in response.text, response.request.url
    assert responses[6].json()["evaluation"]["case"] == "docs"
    assert str(run_id) not in responses[7].text


@pytest.mark.parametrize("sealed", [False, True])
async def test_a_floor_not_reached_is_shown_with_the_score_unless_the_case_is_sealed(
    client: AsyncClient, workspace: UUID, sessions: Sessions, sealed: bool
) -> None:
    team = Team(client, workspace)
    await team.create()
    await team.add(sealed=sealed)
    await team.call("POST", "/publish", json={"version": 1})
    await team.version_2()
    await evaluate(sessions, team, 2, ["failed", "failed"], "composite", floor=0.6)

    gate = await team.call("GET", "/gate", params={"version": 2, "target": "composite"})
    refused = await team.call("POST", "/publish", json={"version": 2})

    unmet = [] if sealed else [{"check": "min_judge", "floor": 0.6, "score": 1 / 3}]
    assert gate.json()["results"][0]["after"]["unmet"] == unmet
    assert refused.json()["detail"]["cases"][0]["after"]["unmet"] == unmet
    assert gate.json()["results"][0]["before"]["unmet"] == []


async def test_a_case_sealed_after_its_evaluation_no_longer_shows_the_floor(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    await team.add()
    await team.call("POST", "/publish", json={"version": 1})
    await team.version_2()
    done = await evaluate(sessions, team, 2, ["failed", "failed"], "composite", floor=0.6)
    case = (await team.call("GET", "/cases")).json()["items"][0]["definition"]
    replaced = await team.call("PUT", "/cases/docs", json={"case": case, "sealed": True})
    assert replaced.status_code == 200, replaced.text

    gate = await team.call("GET", "/gate", params={"version": 2, "target": "composite"})
    shown = await team.call("GET", f"/evaluations/{done['id']}")

    assert gate.json()["results"][0]["after"]["unmet"] == []
    assert "min_judge" not in gate.text + shown.text


async def test_a_case_is_proposed_from_a_stopped_run_with_nothing_expected_or_stored(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    repo = RepoSource(url="https://github.com/acme/demo")

    async def a_run(**more: Any) -> UUID:
        return await create_run(
            sessions,
            parse_spec(flow(team.id)),
            "Write the docs",
            repo,
            workspace_id=workspace,
            workflow_version=(team.id, 1),
            **more,
        )

    async def propose(run_id: UUID):
        return await team.call("POST", "/cases/from-run", json={"run_id": str(run_id)})

    async def ended(run_id: UUID, sha: str | None) -> None:
        sink = PostgresEventSink(sessions)
        now = datetime.now(UTC)
        events: list[tuple[str, str | None, dict[str, JsonValue]]] = [
            ("run_started", None, {}),
            ("tool_call", "a", {"call_id": "1", "tool": "repo.read_file"}),
            ("gate_waiting", "run_record.gate", {}),
            ("gate_waiting", "review", {}),
        ]
        for seq, (kind, node, payload) in enumerate(events, 1):
            await sink.emit(
                RunEvent(
                    run_id=run_id,
                    seq=seq,
                    type=kind,  # pyright: ignore[reportArgumentType]
                    node_id=node,
                    payload=payload,
                    created_at=now,
                )
            )
        async with sessions.begin() as session:
            await session.execute(
                update(Run).where(Run.id == run_id).values(status="waiting", base_sha=sha)
            )

    going = await a_run()
    assert (await propose(going)).json()["detail"]["code"] == "run_not_usable"
    unpinned = await a_run()
    await ended(unpinned, None)
    assert (await propose(unpinned)).status_code == 409
    assert (await propose(uuid4())).status_code == 404

    run_id = await a_run()
    await ended(run_id, "b" * 40)
    proposed = await propose(run_id)

    assert proposed.status_code == 200, proposed.text
    case = proposed.json()["case"]
    assert (case["input"], case["sha"], case["repo"]) == ("Write the docs", "b" * 40, repo.url)
    expect = case["expect"]
    assert expect["ends"] == "review"
    assert not expect["files"] and not expect["findings"] and expect["only_changes"] is None
    assert case["usual"]["tool_calls"] == 1
    assert (await team.call("GET", "/cases")).json()["items"] == []


# --- the Evals page (17.4) ---------------------------------------------------------------------


async def evals(team: Team, path: str = "", **params: str):
    return await team.client.get(f"/evals{path}", params={**team.params, **params})


async def two_versions(client: AsyncClient, workspace: UUID, sessions: Sessions) -> Team:
    """A published version 1 and a worse version 2, on an open case and a sealed one."""
    team = Team(client, workspace)
    await team.create()
    await team.add()
    rubric = [{"id": i, "question": "?", "levels": ["0", "1", "2", "3"]} for i in "abc"]
    await team.call("PUT", "/rubric", json={"rubric": {"criteria": rubric}})
    await team.add(
        id="secret", sealed=True, min_judge=0.9, expect={"ends": "completed", "files": [MARKER]}
    )
    await evaluate(
        sessions, team, 1, ["passed"], "composite", previous=None, cost=0.002, leak=MARKER
    )
    assert (await team.call("POST", "/publish", json={"version": 1})).status_code == 200
    await team.version_2()
    await evaluate(
        sessions, team, 2, ["failed"] * 3, "composite", cost=0.004, leak=MARKER, floor=0.9
    )
    return team


async def test_a_workflow_s_versions_are_read_with_their_figures(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = await two_versions(client, workspace, sessions)

    answer = await evals(team, f"/workflows/{team.id}")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["kind"], body["id"], body["name"], body["cases"]) == (
        "workflow",
        team.id,
        "Flow",
        2,
    )
    assert (body["providers"], body["provider"]) == (["claude"], "claude")
    first, second = body["versions"]
    assert (first["version"], first["compared"], first["score_change"]) == (1, "first", None)
    assert first["figures"]["passing"] == 2
    assert first["figures"]["cost_per_passing_case"] == pytest.approx(0.002)
    assert (second["version"], second["compared"]) == (2, "same")
    assert (second["figures"]["passing"], second["figures"]["total"]) == (0, 2)
    assert second["figures"]["cost_per_passing_case"] is None
    assert (second["score_change"], second["cost_change"]) == (-0.5, None)
    [published] = first["publications"]
    assert (published["target"], published["state"]) == ("composite", "passed")
    # Three runs of a case, all listed.
    assert [len(c["runs"]) for c in second["cases"]] == [3, 3]


async def test_a_sealed_case_shows_its_name_result_and_runs_only(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = await two_versions(client, workspace, sessions)

    detail = await evals(team, f"/workflows/{team.id}")
    listed = await evals(team)

    cases = {c["case"]: c for c in detail.json()["versions"][1]["cases"]}
    sealed = cases["secret"]
    assert (sealed["sealed"], sealed["status"], sealed["score"]) == (True, "failed", 0.5)
    assert [sealed[k] for k in ("judge", "trajectory", "cost_usd", "accepted")] == [None] * 4
    assert sealed["unmet"] == []
    assert cases["docs"]["unmet"] == [{"check": "min_judge", "floor": 0.9, "score": 1 / 3}]
    assert cases["docs"]["cost_usd"] == pytest.approx(0.004)
    assert MARKER not in detail.text
    assert MARKER not in listed.text


async def test_the_page_and_the_gate_give_a_case_the_same_result(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = await two_versions(client, workspace, sessions)

    gate = await team.call("GET", "/gate", params={"version": 2, "target": "composite"})
    detail = await evals(team, f"/workflows/{team.id}")

    page = {c["case"]: c["status"] for c in detail.json()["versions"][1]["cases"]}
    shown = {c["case"]: c["after"]["status"] for c in gate.json()["results"]}
    assert page == shown


async def test_a_change_of_cost_is_given_only_between_complete_costs(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = Team(client, workspace)
    await team.create()
    await team.add()
    await evaluate(sessions, team, 1, ["passed"], "composite", previous=None, cost=0.002)
    assert (await team.call("POST", "/publish", json={"version": 1})).status_code == 200
    await team.version_2()
    await evaluate(sessions, team, 2, ["passed"], "composite", cost=0.005)

    priced = (await evals(team, f"/workflows/{team.id}")).json()["versions"][1]
    await evaluate(sessions, team, 2, ["passed"], "composite", cost=None)
    unpriced = (await evals(team, f"/workflows/{team.id}")).json()["versions"][1]

    assert (priced["score_change"], priced["cost_change"]) == (0, pytest.approx(0.003))
    assert (unpriced["score_change"], unpriced["cost_change"]) == (0, None)


async def test_a_template_says_when_its_workflow_is_the_same_and_what_was_accepted(
    postgres_url: str, redis_url: str, tmp_path: Path
) -> None:
    def case(status: str, workflow: str) -> dict[str, Any]:
        return {
            "case": "docs-gildedrose",
            "case_hash": "c",
            "workflow_hash": workflow,
            "recorded_at": "2026-12-01T10:00:00Z",
            "status": status,
            "score": 0.5 if status == "failed" else 1.0,
            "cost_usd": 0.01,
            "unmet": [{"check": "min_judge", "floor": 0.9, "score": 0.3}]
            if status == "failed"
            else [],
            "accepted": "meant" if status == "failed" else None,
        }

    entries = [
        {"recorded_at": f"2026-12-0{n}T10:00:00Z", "provider": "copilot", "cases": [c]}
        for n, c in enumerate([case("passed", "a"), case("failed", "a"), case("passed", "b")], 1)
    ]
    folder = tmp_path / "generate-docs"
    folder.mkdir()
    (folder / "history.json").write_text(
        json.dumps({"template": "generate-docs", "entries": entries}), encoding="utf-8"
    )
    app = create_app(Settings(database_url=postgres_url, redis_url=redis_url, evals_dir=tmp_path))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        versions = (await client.get("/evals/templates/generate-docs")).json()["versions"]

    assert [v["same_workflow"] for v in versions] == [False, True, False]
    assert [v["cases"][0]["accepted"] for v in versions] == [None, "meant", None]
    assert versions[1]["cases"][0]["unmet"] == [{"check": "min_judge", "floor": 0.9, "score": 0.3}]


async def test_the_list_holds_the_templates_and_the_workflows_with_cases(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = await two_versions(client, workspace, sessions)
    unevaluated = Team(client, workspace)
    await unevaluated.create()
    await unevaluated.add()
    plain = Team(client, workspace)
    await plain.create()

    items = {(i["kind"], i["id"]): i for i in (await evals(team)).json()["items"]}

    assert ("template", "generate-docs") in items and ("template", "audit-codebase") in items
    docs = items["template", "generate-docs"]
    assert docs["latest"]["figures"]["total"] == docs["cases"] > 0
    ours = items["workflow", team.id]
    assert (ours["latest"]["version"], ours["latest"]["figures"]["passing"]) == (2, 0)
    assert (
        items["workflow", unevaluated.id]["cases"],
        items["workflow", unevaluated.id]["latest"],
    ) == (1, None)
    assert ("workflow", plain.id) not in items


async def test_a_built_in_template_has_a_row_per_recording(
    client: AsyncClient, workspace: UUID
) -> None:
    answer = await client.get("/evals/templates/generate-docs")

    body = answer.json()
    assert (body["kind"], body["name"], body["provider"]) == (
        "template",
        "Generate docs",
        "copilot",
    )
    assert len(body["versions"]) >= 3
    first = body["versions"][0]
    assert (first["version"], first["compared"]) == (None, "first")
    assert first["figures"]["cost_per_passing_case"] == pytest.approx((0.0031296 + 0.00104273) / 2)
    assert all(c["runs"] == [] for v in body["versions"] for c in v["cases"])
    # The cases gained floors at the second recording; the third ran the same ones.
    assert [v["compared"] for v in body["versions"][1:3]] == ["cases_changed", "same"]


async def test_unknown_subjects_are_not_found(client: AsyncClient, workspace: UUID) -> None:
    team = Team(client, workspace)

    assert (await evals(team, "/workflows/nothing-here")).status_code == 404
    assert (await client.get("/evals/templates/plan-build-review")).status_code == 404
    assert (await client.get("/evals/templates/nothing")).status_code == 404
    assert (await client.get("/evals", params={"workspace_id": str(uuid4())})).status_code == 404


async def test_another_workspace_s_workflow_is_not_found(
    client: AsyncClient, workspace: UUID, sessions: Sessions
) -> None:
    team = await two_versions(client, workspace, sessions)
    other = uuid4()
    async with sessions.begin() as session:
        session.add(Workspace(id=other, name=f"other-{other.hex[:6]}"))

    found = await client.get(f"/evals/workflows/{team.id}", params={"workspace_id": str(other)})
    listed = await client.get("/evals", params={"workspace_id": str(other)})

    assert found.status_code == 404
    assert team.id not in listed.text


async def test_without_the_histories_no_built_in_template_is_listed(
    postgres_url: str, redis_url: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings(database_url=postgres_url, redis_url=redis_url, evals_dir=tmp_path / "no")
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        listed = await client.get("/evals")

    assert [i for i in listed.json()["items"] if i["kind"] == "template"] == []
    assert "no folder of recording histories" in caplog.text

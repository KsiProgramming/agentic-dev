"""17.1: what `collect` reads from a run, over stand-ins for the store."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.evidence import EvidenceCheck, EvidencePack
from agentic_engine.golden import GoldenCase, GoldenOutcome
from agentic_runtime.findings import FindingsReport
from agentic_worker.golden_eval import collect as module

SESSIONS = cast("async_sessionmaker[AsyncSession]", None)


def _active_and_waited(now: datetime) -> tuple[int, int]:
    return 1000, 0


def case(expect: dict[str, Any], template: str = "plan-build-review", **more: Any) -> GoldenCase:
    return GoldenCase.model_validate(
        {
            "id": "one",
            "template": template,
            "repo": "https://github.com/o/r",
            "sha": "a" * 40,
            "sets": ["full"],
            "expect": expect,
            "budget_usd": 1,
            "timeout_s": 60,
            **more,
        }
    )


TESTS = case({"ends": "approve_pr", "tests_pass": True}, parameters={"checks": True})


def event(kind: str, node: str = "writer", **payload: Any) -> Any:
    return SimpleNamespace(type=kind, node_id=node, payload=payload)


async def collected(
    monkeypatch: pytest.MonkeyPatch,
    of: GoldenCase = TESTS,
    *,
    status: str = "waiting",
    events: list[Any] | None = None,
    artifacts: dict[str, str] | None = None,
) -> GoldenOutcome:
    summary = SimpleNamespace(
        status=status,
        waiting_gate={"node_id": "approve_pr"},
        failure_reason=None,
        cancel_reason=None,
        usage=SimpleNamespace(
            input_tokens=1, output_tokens=1, estimated_usd=Decimal(1), cost_complete=False
        ),
        times=SimpleNamespace(at=_active_and_waited),
        finished_at=datetime.now(UTC),
    )

    async def get_run_summary(*_: Any) -> Any:
        return summary

    async def list_run_events(*_: Any) -> list[Any]:
        return events or [event("node_started")]

    async def saved_changes(*_: Any) -> list[Any]:
        return []

    async def get_run_artifact(_: Any, __: Any, name: str) -> Any:
        content = (artifacts or {}).get(name)
        return None if content is None else (SimpleNamespace(content=content), None)

    for stand_in in (get_run_summary, list_run_events, saved_changes, get_run_artifact):
        monkeypatch.setattr(module, stand_in.__name__, stand_in)
    return await module.collect(SESSIONS, uuid4(), of)


def pack(status: str | None) -> str:
    checks = [EvidenceCheck(kind="build", status="passed", required=True, summary="built")]
    if status is not None:
        checks.append(
            EvidenceCheck.model_validate(
                {"kind": "tests", "status": status, "required": True, "summary": "ran"}
            )
        )
    return EvidencePack(
        gate="approve_pr", node="implement", path=".", checks=checks, rounds_left=0
    ).model_dump_json()


@pytest.mark.parametrize(
    ("status", "read"),
    [("passed", "passed"), ("failed", "failed"), ("error", "error"), (None, "absent")],
)
async def test_the_tests_status_is_read_from_the_evidence_pack(
    monkeypatch: pytest.MonkeyPatch, status: str | None, read: str
) -> None:
    outcome = await collected(monkeypatch, artifacts={"approve_pr.evidence.json": pack(status)})
    assert outcome.tests == read
    assert outcome.usage.cost_usd is None  # an unpriced part: the figure is not the cost


async def test_a_run_with_no_evidence_pack_leaves_the_tests_unread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = await collected(monkeypatch)
    assert outcome.tests is None and "evidence" in outcome.unread["tests"]


async def test_a_report_s_checks_that_did_not_run_are_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def check(tool: str, status: str) -> dict[str, Any]:
        return {"path": ".", "kind": "repo", "tool": tool, "status": status, "reason": "x"}

    report: dict[str, Any] = {
        "scanner": "merged",
        "checks": [check("ruff", "ran"), check("osv-scanner", "skipped"), check("agent", "failed")],
        "findings": [],
        "counts": {},
        "truncated": False,
    }
    audit = case({"ends": "completed"}, "audit-codebase")
    outcome = await collected(
        monkeypatch,
        audit,
        status="completed",
        artifacts={"findings.json": FindingsReport.model_validate(report).model_dump_json()},
    )
    assert outcome.checks_ran == ["ruff"]
    assert outcome.checks_failed == ["agent: x"]


async def test_a_branch_that_could_not_be_saved_leaves_the_changes_unread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcome = await collected(
        monkeypatch, events=[event("node_started"), event("branch_save_failed")]
    )
    assert outcome.changes is None and "saved" in outcome.unread["changes"]


@pytest.mark.parametrize("status", ["completed", "failed", "waiting"])
async def test_a_provider_that_failed_a_step_makes_the_run_unjudged(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    events = [event("node_started"), event("node_failed", error="copilot_rate_limited: later")]
    outcome = await collected(monkeypatch, status=status, events=events)
    assert outcome.error is not None and "copilot_rate_limited" in outcome.error


async def test_a_step_that_failed_for_its_own_reason_is_judged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [event("node_started"), event("node_failed", error="the answer was not valid")]
    outcome = await collected(monkeypatch, status="failed", events=events)
    assert outcome.error is None


@pytest.mark.parametrize(
    "failure",
    [
        "copilot_rate_limited: try later",
        "Copilot could not start: no such file",
        "Copilot aborted",
        "Copilot error (500): boom",
        "Claude API error 529: overloaded",
    ],
)
def test_a_provider_that_fails_is_not_the_template_s_failure(failure: str) -> None:
    assert module._PROVIDER_ERROR.search(failure)  # pyright: ignore[reportPrivateUsage]


async def test_the_events_give_the_trajectory_and_the_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read: dict[str, Any] = {"name": "repo.read_file", "arguments": {"path": "a"}}
    events = [
        event("node_started"),
        event("usage", model="b-model"),
        event("tool_call", call_id="1", **read),
        event("tool_result", call_id="1", is_error=True),
        event("tool_call", call_id="2", **read),
        event("usage", model="a-model"),
        event("gate_waiting", "approve_pr"),
    ]
    outcome = await collected(monkeypatch, events=events)
    assert outcome.models == ["a-model", "b-model"]
    assert outcome.trajectory is not None
    assert outcome.trajectory.model_dump() == {
        "agents": 1,
        "tool_calls": 2,
        "failed_calls": 1,
        "repeated_calls": 1,
        "wasted_calls": 2,
        "send_backs": 0,
        "unplanned_pauses": 0,
    }

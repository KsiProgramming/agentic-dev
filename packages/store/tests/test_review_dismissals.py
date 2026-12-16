"""A gate with `review` (13.6): the pending gate carries the review's comments, an approval may
dismiss some by fingerprint (stored on the approval and carried to the engine), and a dismissal
that does not fit what the gate showed is refused with a fixed code."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.gate import GateComment, GateDecision
from agentic_engine.graph import checkpoint_serde
from agentic_engine.review_gate import ReviewFinding, ReviewShown
from agentic_store import (
    Approval,
    AuditEvent,
    ChangesNotAllowedError,
    InvalidDismissalError,
    InvalidSendBackError,
    NoRoundsLeftError,
    Run,
    RunEventRow,
    pending_decision,
    pending_gate,
    record_approval,
)

from .test_approvals import paused_run

pytestmark = pytest.mark.integration


def comment(fingerprint: str, path: str, line: int) -> ReviewFinding:
    return ReviewFinding(
        fingerprint=fingerprint, severity="medium", category="correctness", lenses=["correctness"],
        path=path, line=line, message="Look.", node_id="writer", in_diff=True,
    )  # fmt: skip


SHOWN = ReviewShown.model_validate(
    {
        "from": "review.json", "version": 1, "block_at": "high", "rounds_left": 1,
        "comments": [comment("a" * 8, "a.py", 3), comment("b" * 8, "b.py", 9)],
        "failed_lenses": ["performance"], "counts": {"medium": 2},
    }
)  # fmt: skip


async def reviewed_run(
    sessions: async_sessionmaker[AsyncSession], with_review: bool = True
) -> UUID:
    """A run paused at its gate, as a gate with `review` shows itself on its next pass."""
    run_id = await paused_run(sessions, InMemorySaver(serde=checkpoint_serde()))
    payload = {"title": "Merge?", "artifact": ""}
    if with_review:
        payload["review"] = SHOWN.model_dump(mode="json", by_alias=True)  # type: ignore[assignment]
    async with sessions.begin() as session:
        seq = await session.scalar(
            select(func.max(RunEventRow.seq)).where(RunEventRow.run_id == run_id)
        )
        session.add(
            RunEventRow(
                run_id=run_id, seq=(seq or 0) + 1, type="gate_waiting", node_id="gate",
                payload=payload, created_at=datetime.now(UTC),
            )
        )  # fmt: skip
        await session.execute(update(Run).where(Run.id == run_id).values(status="waiting"))
        # The first pause was decided already, so this is the gate's next pass.
        session.add(Approval(run_id=run_id, node_id="gate", iteration=1, decision="approve"))
    return run_id


async def test_the_pending_gate_carries_the_reviews_comments(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions)

    shown = (await pending_gate(sessions, run_id)).review

    assert shown is not None
    assert [(c.fingerprint, c.path, c.line) for c in shown.comments] == [
        ("a" * 8, "a.py", 3), ("b" * 8, "b.py", 9),
    ]  # fmt: skip
    assert shown.failed_lenses == ["performance"]
    assert shown.rounds_left == 1


async def test_an_approval_stores_its_dismissals_and_the_engine_is_handed_them(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions)

    recorded = await record_approval(
        sessions, run_id, "gate", GateDecision(decision="approve", dismissed=["a" * 8])
    )

    assert recorded.dismissed == ["a" * 8]
    async with sessions() as session:
        stored = await session.scalar(
            select(Approval.dismissed).where(Approval.run_id == run_id, Approval.iteration == 2)
        )
    assert stored == ["a" * 8]
    decision = await pending_decision(sessions, run_id)
    assert decision is not None and decision.dismissed == ["a" * 8]


async def test_a_comment_the_gate_did_not_show_cannot_be_dismissed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions)

    with pytest.raises(InvalidDismissalError) as refused:
        await record_approval(
            sessions, run_id, "gate", GateDecision(decision="approve", dismissed=["zzzzzzzz"])
        )

    assert refused.value.code == "unknown_dismissal"
    assert await pending_decision(sessions, run_id) is None  # nothing was recorded


async def test_the_same_comment_twice_is_refused(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions)

    with pytest.raises(InvalidDismissalError) as refused:
        await record_approval(
            sessions, run_id, "gate",
            GateDecision(decision="approve", dismissed=["a" * 8, "a" * 8]),
        )  # fmt: skip

    assert refused.value.code == "duplicate_dismissal"


async def test_a_gate_with_no_review_takes_no_dismissals(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions, with_review=False)

    with pytest.raises(InvalidDismissalError) as refused:
        await record_approval(
            sessions, run_id, "gate", GateDecision(decision="approve", dismissed=["a" * 8])
        )

    assert refused.value.code == "dismiss_not_allowed"


async def test_findings_are_sent_back_by_a_person_stored_audited_and_handed_on(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """13.12: a request for changes at a review gate names the findings to send back, with no
    `on_changes` on the gate, and may dismiss others."""
    run_id = await reviewed_run(sessions)

    recorded = await record_approval(
        sessions, run_id, "gate",
        GateDecision(decision="changes", send_back=["a" * 8], dismissed=["b" * 8]),
    )  # fmt: skip

    assert recorded.send_back == ["a" * 8]
    decision = await pending_decision(sessions, run_id)
    assert decision is not None and decision.send_back == ["a" * 8]
    assert decision.dismissed == ["b" * 8]
    async with sessions() as session:
        entry = await session.scalar(
            select(AuditEvent).where(AuditEvent.action == "gate.findings_sent_back")
        )
    assert entry is not None and entry.details == {"findings": 1, "dismissed": 1}


@pytest.mark.parametrize(
    ("send_back", "dismissed", "code"),
    [
        (["zzzzzzzz"], None, "unknown_send_back"),
        (["a" * 8, "a" * 8], None, "duplicate_send_back"),
        (["a" * 8], ["a" * 8], "send_back_and_dismiss"),
    ],
)
async def test_a_send_back_that_does_not_fit_is_refused_with_a_code(
    sessions: async_sessionmaker[AsyncSession],
    send_back: list[str],
    dismissed: list[str] | None,
    code: str,
) -> None:
    run_id = await reviewed_run(sessions)

    with pytest.raises(InvalidSendBackError) as refused:
        await record_approval(
            sessions, run_id, "gate",
            GateDecision(decision="changes", send_back=send_back, dismissed=dismissed),
        )  # fmt: skip

    assert refused.value.code == code
    assert await pending_decision(sessions, run_id) is None


async def test_a_gate_with_no_review_takes_no_send_back(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions, with_review=False)

    with pytest.raises(InvalidSendBackError) as refused:
        await record_approval(
            sessions, run_id, "gate", GateDecision(decision="changes", send_back=["a" * 8])
        )

    assert refused.value.code == "send_back_not_allowed"


async def test_with_no_round_left_nothing_goes_back(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    run_id = await reviewed_run(sessions)
    async with sessions.begin() as session:
        row = await session.scalar(
            select(RunEventRow)
            .where(RunEventRow.run_id == run_id, RunEventRow.type == "gate_waiting")
            .order_by(RunEventRow.seq.desc())
        )
        assert row is not None
        shown = dict(row.payload)
        shown["review"] = {**shown["review"], "rounds_left": 0}  # pyright: ignore[reportGeneralTypeIssues]
        row.payload = shown

    with pytest.raises(NoRoundsLeftError):
        await record_approval(
            sessions, run_id, "gate", GateDecision(decision="changes", send_back=["a" * 8])
        )

    # A person's own words need `on_changes`, which this gate lacks.
    with pytest.raises(ChangesNotAllowedError):
        await record_approval(
            sessions, run_id, "gate",
            GateDecision(
                decision="changes", comments=[GateComment(item="spec", text="x")]
            ),
        )  # fmt: skip

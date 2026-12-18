"""Why beside the diff (14.2) in the worker: a gate's review and a saved version carry `why`, and
a replay that fails leaves it out."""

import json
import shutil
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.events import RunEvent
from agentic_engine.gate import FileChange
from agentic_engine.spec import parse_spec
from agentic_sandbox import FakeSandboxManager, RepoSource, Sandbox, add_worktree
from agentic_sandbox.testing import make_repo
from agentic_store import PostgresEventSink, create_run
from agentic_worker.review import SandboxGateReview
from agentic_worker.why import RunWhy

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (shutil.which("sh") and shutil.which("git")), reason="needs sh and git on the host"
    ),
]

SPEC = (
    Path(__file__).resolve().parents[2]
    / "engine"
    / "tests"
    / "fixtures"
    / "specs"
    / "valid"
    / "single-agent.json"
)
_COMMIT = "git add -A && git -c user.name=t -c user.email=t@e.invalid -c commit.gpgsign=false"


async def _emit(
    sessions: async_sessionmaker[AsyncSession],
    run_id: UUID,
    seq: int,
    kind: str,
    node: str,
    payload: dict[str, Any],
) -> None:
    await PostgresEventSink(sessions).emit(
        RunEvent(
            run_id=run_id,
            seq=seq,
            type=kind,
            node_id=node,
            payload=payload,
            created_at=datetime.now(UTC),
        )
    )


def _call(seq: int, call_id: str, content: str, note: str | None = None) -> dict[str, Any]:
    args: dict[str, Any] = {"path": "README.md", "content": content}
    if note:
        args["description"] = note
    return {"call_id": call_id, "name": "repo.write_file", "arguments": args}


@pytest.fixture
async def sandbox(tmp_path: Path, run_id: UUID) -> AsyncIterator[Sandbox]:
    make_repo(tmp_path / "repos" / "hello", {"README.md": "# Hello\n"})
    manager = FakeSandboxManager(local_root=tmp_path / "repos")
    async with manager.open(run_id, RepoSource(url=str(tmp_path / "repos" / "hello"))) as box:
        yield box


@pytest.fixture
async def run_id(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    return await create_run(sessions, parse_spec(json.loads(SPEC.read_text("utf-8"))), "go")


async def test_a_gate_review_carries_why_for_a_writer_written_twice(
    sandbox: Sandbox, sessions: async_sessionmaker[AsyncSession], run_id: UUID
) -> None:
    final = "# Hello\nsecond\n"
    tree = await add_worktree(sandbox, run_id, "writer")
    done = await tree.exec(
        ["sh", "-c", f"printf '# Hello\\nsecond\\n' > README.md && {_COMMIT} commit -q -m w"]
    )
    assert done.exit_code == 0
    await _emit(sessions, run_id, 1000, "text_delta", "writer", {"text": "Adding a line"})
    await _emit(
        sessions, run_id, 1001, "tool_call", "writer", _call(1001, "c1", "# Hello\nfirst\n")
    )
    await _emit(sessions, run_id, 1002, "text_delta", "writer", {"text": "Rewording it"})
    await _emit(sessions, run_id, 1003, "tool_call", "writer", _call(1003, "c2", final))
    spec = parse_spec(json.loads(SPEC.read_text("utf-8")))
    review = SandboxGateReview(sandbox, run_id, {"writer"}, why=RunWhy(sessions, run_id, spec))

    [change] = await review.changes(["writer"])

    assert change.why is not None
    [r] = change.why.ranges
    assert (r.start, r.end, r.last.seq, r.last.note) == (2, 2, 1003, "Rewording it")
    assert [t.seq for t in r.touched] == [1001]
    assert r.touched[0].note == "Adding a line"


async def test_a_replay_that_fails_leaves_why_out(sandbox: Sandbox, run_id: UUID) -> None:
    class Broken:
        def __call__(self) -> None:
            raise RuntimeError("database gone")

    spec = parse_spec(json.loads(SPEC.read_text("utf-8")))
    why = RunWhy(Broken(), run_id, spec)  # type: ignore[arg-type]
    change = FileChange(
        node_id="writer", path="a", status="added", editable=True, before=None, after="x\n"
    )
    assert await why.annotate([change]) == [change]

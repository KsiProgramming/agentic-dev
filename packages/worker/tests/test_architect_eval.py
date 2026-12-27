"""The Architect evaluation runner (9.10): replay of recorded drafts through today's code, the
regression gate, and the live path on the Copilot fake, scripted to call `propose_ops`. The live
test asserts what the Architect receives (lessons 1): the goal and base between tags, the six
draft tools, and the seeded profile reachable through `get_repo_profile`."""

import asyncio
import json
import shutil
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.architect_eval import (
    ArchitectEvalCase,
    ArchitectEvalReport,
    RecordedRound,
    RecordedUsage,
    Recording,
    new_report,
    set_metrics,
)
from agentic_engine.tool_manifests import ARCHITECT_TOOLS
from agentic_runtime import AgentRuntime, ToolExecutor
from agentic_runtime.copilot import (
    AssistantMessage,
    CopilotRuntime,
    SessionIdle,
    UsageReport,
)
from agentic_runtime.copilot_fake import CallTool, FakeCopilotConnector, Step
from agentic_store import StoredRun
from agentic_store.models import WorkspaceTemplate
from agentic_worker.architect_eval import (
    RoundRecorder,
    live_case,
    regressions,
    replay_case,
    run_replay,
    seed_eval_workspace,
)
from agentic_worker.architect_eval.cli import format_report, main
from agentic_worker.architect_eval.loader import find_root
from agentic_worker.evaluation import write_json

pytestmark = pytest.mark.integration

REAL_ROOT = find_root()
PROPOSE = "architect__propose_ops"
DRAFT_TOOLS = ARCHITECT_TOOLS - {"architect.validate", "architect.estimate"}
RATIONALE = "Writes the docs the goal asks for."
GOOD: list[dict[str, Any]] = [
    {
        "op": "addNode",
        "node": {
            "type": "agent",
            "id": "write",
            "role": "Writer",
            "instructions": "Write.",
            "rationale": RATIONALE,
        },
        "at": {"after": "agent_1"},
    },
    {"op": "removeNode", "node_id": "agent_1"},
]
BAD: list[dict[str, Any]] = [{"op": "removeNode", "node_id": "ghost"}]
TAIL: list[Step] = [
    UsageReport(model="gpt-test", input_tokens=100, output_tokens=20),
    AssistantMessage("A one step draft."),
    SessionIdle(),
]


def case_of(id: str = "docs", **fields: Any) -> ArchitectEvalCase:
    return ArchitectEvalCase.model_validate(
        {
            "id": id,
            "goal": "Document the public API of the repo",
            "repo": "pypa/sampleproject",
            "profile": "sampleproject",
            "base": {"name": "Docs"},
            **fields,
        }
    )


def recording(case: str, *rounds: list[dict[str, Any]], status: str = "valid") -> Recording:
    return Recording(
        case=case,
        provider="copilot",
        model="gpt-test",
        recorded_at=datetime(2026, 12, 1, tzinfo=UTC),
        status=status,
        rounds=[RecordedRound(ops=r) for r in rounds],
        usage=RecordedUsage(input_tokens=100, output_tokens=20, cost_usd=0.05),
        seconds=12.5,
    )


async def replay(
    sessions: async_sessionmaker[AsyncSession],
    cases: list[ArchitectEvalCase],
    recordings: dict[str, Recording],
) -> ArchitectEvalReport:
    workspace = await seed_eval_workspace(sessions, cases, REAL_ROOT)
    return await run_replay(sessions, workspace, cases, recordings)


async def test_replay_of_a_round_one_and_a_round_two_recording(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    first, second = case_of("docs-one"), case_of("docs-two", expect={"max_rounds": 2})

    report = await replay(
        sessions,
        [first, second],
        {
            "docs-one": recording("docs-one", GOOD),
            "docs-two": recording("docs-two", BAD, GOOD),
        },
    )

    one, two = report.cases
    assert (one.status, one.rounds, one.first_time_valid, one.passed) == ("valid", 1, True, True)
    assert (two.status, two.rounds, two.first_time_valid, two.passed) == ("valid", 2, False, True)
    assert (one.cost_usd, one.seconds, one.input_tokens) == (0.05, 12.5, 100)
    metrics = report.metrics
    assert (metrics.first_time_valid.value, metrics.first_time_valid.n) == (0.5, 2)
    assert metrics.rounds_to_valid.mean.value == 1.5
    assert report.kind == "replay"
    assert ArchitectEvalReport.model_validate_json(report.model_dump_json()) == report


async def test_replay_stops_at_the_first_valid_round_as_a_draft_does(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of()

    report = await replay(sessions, [case], {"docs": recording("docs", GOOD, BAD, BAD)})

    assert (report.cases[0].status, report.cases[0].rounds) == ("valid", 1)


async def test_three_bad_rounds_are_an_invalid_draft(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of(expect={"valid": False})

    report = await replay(
        sessions, [case], {"docs": recording("docs", BAD, BAD, BAD, status="invalid")}
    )

    result = report.cases[0]
    assert (result.status, result.rounds, result.first_time_valid) == ("invalid", 3, False)
    assert result.passed  # the case expected it


async def test_a_recording_with_no_rounds_keeps_its_recorded_status(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    report = await replay(sessions, [case_of()], {"docs": recording("docs", status="no_proposal")})

    assert (report.cases[0].status, report.cases[0].rounds) == ("no_proposal", 0)


async def test_a_draft_that_failed_live_stays_failed_in_a_replay(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    report = await replay(
        sessions, [case_of()], {"docs": recording("docs", BAD, BAD, status="failed")}
    )

    assert report.cases[0].status == "failed"
    assert report.metrics.first_time_valid.n == 0


async def test_a_template_and_a_stored_base_replay_through_the_real_tool(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    template = recording("tpl")
    spec = json.loads((REAL_ROOT / "cases" / "chat-add-reviewer.json").read_text("utf-8"))
    chat = ArchitectEvalCase.model_validate(spec)
    review = {
        "op": "addNode",
        "node": {
            "type": "agent",
            "id": "reviewer",
            "role": "Reviewer",
            "instructions": "Review the diff.",
            "tools": ["repo.diff"],
            "rationale": "Checks the writer's diff before anyone is asked to approve it.",
        },
        "at": {"after": "writer"},
    }
    cases = [case_of("tpl", expect={"template": "generate-docs"}), chat]
    template = template.model_copy(
        update={
            "rounds": [
                RecordedRound(ops=[], from_template={"id": "generate-docs", "parameters": {}}),
            ]
        }
    )

    report = await replay(
        sessions,
        cases,
        {"tpl": template, chat.id: recording(chat.id, [review])},
    )

    by_id = {c.id: c for c in report.cases}
    # The stored base opened, with the reviewer added behind its gate.
    assert (by_id[chat.id].status, by_id[chat.id].passed) == ("valid", True)
    # `from_template` reached the tool: the template's nodes have no rationale yet, so the
    # round is not valid, but the draft is based on it.
    assert (by_id["tpl"].status, by_id["tpl"].based_on) == ("invalid", "generate-docs")
    assert by_id["tpl"].expect == {"valid": False, "template": True}


async def test_the_seeded_workspace_has_no_workspace_templates_and_its_own_profiles(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    cases = [
        case_of(),
        ArchitectEvalCase.model_validate_json(
            (REAL_ROOT / "cases" / "chat-repair-removed-gate.json").read_text("utf-8")
        ),
    ]

    workspace = await seed_eval_workspace(sessions, cases, REAL_ROOT)

    async with sessions() as session:
        offered = await session.scalar(
            select(func.count())
            .select_from(WorkspaceTemplate)
            .where(WorkspaceTemplate.workspace_id == workspace.id)
        )
    assert offered == 0
    assert set(workspace.bases) == {c.id for c in cases}
    assert workspace.bases["chat-repair-removed-gate"].pending_ops is not None
    assert workspace.bases["docs"].name == "Docs"


# --- the regression gate ----------------------------------------------------------------------


async def test_a_recording_today_refuses_is_a_regression_the_check_names(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of(expect={"max_rounds": 3})
    good = await replay(sessions, [case], {"docs": recording("docs", GOOD)})
    # The code changed (or a bad recording was committed): the same case now ends invalid.
    worse = await replay(
        sessions, [case], {"docs": recording("docs", BAD, BAD, BAD, status="invalid")}
    )

    assert regressions(good, good) == []
    found = regressions(worse, good)
    assert any(line.startswith("docs: passed in the baseline and now fails") for line in found)
    assert any("first-time-valid fell from 1 to 0" in line for line in found)
    # A case that failed in the baseline may fail now; an improvement is no regression.
    assert regressions(good, worse) == []


async def test_a_case_gone_from_the_recordings_is_a_regression(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of()
    good = await replay(sessions, [case], {"docs": recording("docs", GOOD)})
    gone = new_report("replay", set_metrics([]), cases=[])

    assert regressions(gone, good) == ["docs: passed in the baseline and has no recording now"]


async def test_check_exits_1_and_names_the_case(
    sessions: async_sessionmaker[AsyncSession],
    postgres_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "architect"
    (root / "cases").mkdir(parents=True)
    (root / "recordings").mkdir()
    shutil.copytree(REAL_ROOT / "profiles", root / "profiles")
    case = case_of(expect={"max_rounds": 3})
    write_json(root / "cases" / "docs.json", case)
    write_json(root / "recordings" / "docs.json", recording("docs", GOOD))
    good = await replay(sessions, [case], {"docs": recording("docs", GOOD)})
    write_json(root / "baseline.json", good)
    monkeypatch.setenv("DATABASE_URL", postgres_url)

    def run(*args: str) -> int:
        try:
            main(["replay", "--root", str(root), *args])
        except SystemExit as e:
            return int(e.code or 0)
        return 0

    assert await asyncio.to_thread(run, "--check") == 0
    write_json(
        root / "recordings" / "docs.json", recording("docs", BAD, BAD, BAD, status="invalid")
    )
    capsys.readouterr()

    assert await asyncio.to_thread(run, "--check") == 1
    assert "Architect eval regression: docs: passed in the baseline" in capsys.readouterr().err
    assert await asyncio.to_thread(run) == 0  # without --check it only reports


def test_the_report_lines_say_what_failed() -> None:
    case = case_of(expect={"template": "generate-docs"})
    from agentic_engine.architect_eval import case_result

    result = case_result(
        case, status="valid", rounds=2, valid_round=2, spec=None, template="audit-codebase"
    )
    report = new_report("replay", set_metrics([result]), cases=[result])

    text = "\n".join(format_report(report))

    assert "FAIL docs: valid, 2 rounds, audit-codebase [template]" in text
    assert "first-time-valid:     0% (n=1)" in text


# --- the live path ----------------------------------------------------------------------------


class Opener:
    def __init__(self, connector: FakeCopilotConnector) -> None:
        self.connector = connector
        self.opened: list[StoredRun] = []

    @asynccontextmanager
    async def __call__(
        self, run: StoredRun, tools: ToolExecutor | None
    ) -> AsyncGenerator[AgentRuntime]:
        self.opened.append(run)
        yield CopilotRuntime(self.connector, tools=tools)


async def test_the_live_path_gives_the_architect_the_goal_the_tools_and_the_seeded_profile(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of()
    workspace = await seed_eval_workspace(sessions, [case], REAL_ROOT)
    connector = FakeCopilotConnector(
        [
            CallTool("architect__get_repo_profile", {"repo": "pypa/sampleproject"}, call_id="p1"),
            CallTool(PROPOSE, {"ops": cast(JsonValue, BAD)}, call_id="c1"),
            CallTool(PROPOSE, {"ops": []}, call_id="refused"),  # refused: not a round
            CallTool(PROPOSE, {"ops": cast(JsonValue, GOOD)}, call_id="c2"),
            *TAIL,
        ]
    )

    result, kept = await live_case(
        sessions, workspace, case, Opener(connector), provider="copilot", commit="abc"
    )

    session = connector.sessions[0]
    offered = {t.name.replace("__", ".", 1) for t in session.spec.tools}
    assert offered == DRAFT_TOOLS and len(offered) == 8
    sent = session.prompts[0]
    assert sent.count("<goal>") == 1 and "Document the public API of the repo" in sent
    assert sent.count("<base-workflow>") == 1 and "agent_1" in sent
    assert "`pypa/sampleproject`" in session.spec.system_prompt
    profile = json.loads(session.tool_replies[0].text)
    assert profile["facts"]["sha"] == "621e4974ca25ce531773def586ba3ed8e736b3fc"
    assert profile["facts"]["ci_files"], "the seeded profile's CI files are what the agent reads"

    assert (result.status, result.rounds, result.first_time_valid) == ("valid", 2, False)
    assert kept.status == "valid" and kept.commit == "abc" and kept.provider == "copilot"
    assert [r.ops for r in kept.rounds] == [BAD, GOOD], "the refused empty call is not a round"
    assert (kept.usage.input_tokens, kept.usage.output_tokens) == (100, 20)
    assert kept.model == "gpt-test"


async def test_a_recording_holds_no_tool_answer_and_no_final_text(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of()
    workspace = await seed_eval_workspace(sessions, [case], REAL_ROOT)
    connector = FakeCopilotConnector(
        [
            CallTool("architect__get_repo_profile", {"repo": "pypa/sampleproject"}, call_id="p1"),
            CallTool(PROPOSE, {"ops": cast(JsonValue, GOOD)}, call_id="c1"),
            *TAIL,
        ]
    )

    _, kept = await live_case(sessions, workspace, case, Opener(connector), provider="copilot")

    text = kept.model_dump_json()
    assert "A one step draft." not in text
    assert "ci_files" not in text and "readme" not in text.lower()
    assert set(json.loads(text)) == {
        "version",
        "case",
        "provider",
        "model",
        "recorded_at",
        "commit",
        "status",
        "rounds",
        "usage",
        "seconds",
    }


def test_the_round_recorder_ignores_other_tools_and_failed_calls() -> None:
    from agentic_runtime import ToolCall, ToolResult

    recorder = RoundRecorder()
    recorder(ToolCall(call_id="a", name="architect__list_primitives", arguments={}))
    recorder(ToolResult(call_id="a", output="{}"))
    recorder(ToolCall(call_id="b", name="architect.propose_ops", arguments={"ops": [{"op": "x"}]}))
    recorder(ToolResult(call_id="b", output="boom", is_error=True))
    recorder(
        ToolCall(
            call_id="c",
            name="architect__propose_ops",
            arguments={"ops": [{"op": "y"}], "from_template": {"id": "t"}},
        )
    )
    recorder(ToolResult(call_id="c", output="{}"))

    assert [(r.ops, r.from_template) for r in recorder.rounds] == [([{"op": "y"}], {"id": "t"})]


async def test_replay_case_survives_a_base_that_cannot_open(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    case = case_of()
    workspace = await seed_eval_workspace(sessions, [case], REAL_ROOT)
    # A base naming a stored workflow the workspace does not have.
    ghost = case_of("ghost", kind="message", base={"spec": {"spec_version": "0", "id": "g"}})
    workspace.bases["ghost"] = workspace.bases["docs"].__class__(
        workflow_id="not-there", base_version=1
    )

    result = await replay_case(sessions, workspace, ghost, recording("ghost", GOOD))

    assert result.status == "failed"

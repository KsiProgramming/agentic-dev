"""The stack's fake drafting agent (15.5): the e2e stack's canned drafts pass the platform's
checks, so the screens can be tried with no provider."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import pytest

from agentic_engine.templates.parameters_cases import template_parameter_cases
from agentic_runtime import AgentRuntime, ToolExecutor
from agentic_runtime.fake import FakeRuntime
from agentic_store import StoredRun
from agentic_worker.definition_draft import DefinitionTask, draft_definition
from agentic_worker.fake_definitions import DefinitionFakeRuntime

FILES = Path(__file__).resolve().parents[3] / "evals" / "definitions" / "files"


@asynccontextmanager
async def opener(_run: StoredRun, tools: ToolExecutor | None) -> AsyncGenerator[AgentRuntime]:
    yield DefinitionFakeRuntime(FakeRuntime(tools=tools), tools)


async def draft(task: DefinitionTask):
    return await draft_definition(opener, uuid4(), task, provider="claude")


@pytest.mark.parametrize(
    ("kind", "file"),
    [("tool", "team-service.md"), ("skill", "adr-guide.md"), ("template", "flow-readme.md")],
)
async def test_the_fake_drafts_pass_the_checks(kind: str, file: str) -> None:
    text = (FILES / file).read_text(encoding="utf-8")
    spec = template_parameter_cases()["spec"] if kind == "template" else None
    outcome = await draft(DefinitionTask(kind, text, file, spec=spec))  # pyright: ignore[reportArgumentType]

    assert (outcome.status, outcome.failure) == ("ready", None), outcome.result
    assert [r["valid"] for r in outcome.rounds] == [True]


async def test_the_fake_finds_nothing_when_told_to() -> None:
    outcome = await draft(DefinitionTask("skill", "# X\n\n[fake:nothing]\n", "x.md"))

    assert outcome.status == "nothing_found"

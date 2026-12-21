"""Folder rule files in repo tool results (15.1), through the real routed tools: the first call
of an agent that names a path inside a folder gets that folder's file, once, whichever branch
answered it."""

from uuid import UUID

from agentic_runtime.rules import RuleFile, RuleFiles, RuleFolders
from agentic_sandbox import Sandbox
from agentic_tools.repo import open_repo_tools

SRC = RuleFile(path="src/AGENTS.md", text="Use pytest in src.", chars=18)
PKG = RuleFile(path="src/pkg/AGENTS.md", text="Keep packages flat.", chars=19)


def folders() -> RuleFolders:
    return RuleFolders(RuleFiles(folders=(PKG, SRC)))


async def test_a_read_in_a_folder_gets_its_files_once_outermost_first(
    sandbox: Sandbox, run_id: UUID
) -> None:
    rules = folders()
    rules.enter("reader")
    async with open_repo_tools(sandbox, run_id=run_id, rules=rules) as tools:
        first = await tools.call(
            "repo.read_file", {"path": "src/pkg/deep/mod.py"}, node_id="reader"
        )
        second = await tools.call(
            "repo.read_file", {"path": "src/pkg/deep/mod.py"}, node_id="reader"
        )
        listing = await tools.call("repo.list_files", {"path": "docs"}, node_id="reader")

    assert not first.is_error
    assert first.text.index('<repo-rules path="src/AGENTS.md">') < first.text.index(
        '<repo-rules path="src/pkg/AGENTS.md">'
    )
    assert "1\tX = 1" in first.text and "Use pytest in src." in first.text
    assert "<repo-rules" not in second.text and "1\tX = 1" in second.text
    assert "<repo-rules" not in listing.text


async def test_a_search_and_a_listing_name_a_folder_by_their_path(
    sandbox: Sandbox, run_id: UUID
) -> None:
    rules = folders()
    rules.enter("reader")
    async with open_repo_tools(sandbox, run_id=run_id, rules=rules) as tools:
        searched = await tools.call(
            "repo.search", {"pattern": "X", "path": "src/pkg"}, node_id="reader"
        )

    assert 'path="src/AGENTS.md"' in searched.text and 'path="src/pkg/AGENTS.md"' in searched.text


async def test_a_write_gets_the_folders_files_and_a_call_outside_gets_none(
    sandbox: Sandbox, run_id: UUID
) -> None:
    rules = folders()
    rules.enter("impl")
    async with open_repo_tools(sandbox, run_id=run_id, writers=["impl"], rules=rules) as tools:
        escaped = await tools.call("repo.read_file", {"path": "../src/app.py"}, node_id="impl")
        wrote = await tools.call(
            "repo.write_file", {"path": "src/new.py", "content": "x = 1\n"}, node_id="impl"
        )

    assert escaped.is_error and "<repo-rules" not in escaped.text
    assert wrote.text.startswith("wrote src/new.py") and 'path="src/AGENTS.md"' in wrote.text


async def test_each_agent_is_given_the_files_once_and_a_tool_node_none(
    sandbox: Sandbox, run_id: UUID
) -> None:
    rules = folders()
    rules.enter("one")
    rules.enter("two")
    async with open_repo_tools(sandbox, run_id=run_id, rules=rules) as tools:
        one = await tools.call("repo.read_file", {"path": "src/app.py"}, node_id="one")
        two = await tools.call("repo.read_file", {"path": "src/app.py"}, node_id="two")
        node = await tools.call("repo.read_file", {"path": "src/app.py"}, node_id="a-tool-node")
        bare = await tools.call("repo.read_file", {"path": "src/app.py"})

    assert "<repo-rules" in one.text and "<repo-rules" in two.text
    assert "<repo-rules" not in node.text and "<repo-rules" not in bare.text


async def test_an_agent_that_ended_is_given_them_again_when_it_runs_again(
    sandbox: Sandbox, run_id: UUID
) -> None:
    rules = folders()
    async with open_repo_tools(sandbox, run_id=run_id, rules=rules) as tools:
        rules.enter("loop")
        first = await tools.call("repo.read_file", {"path": "src/app.py"}, node_id="loop")
        rules.leave("loop")
        rules.enter("loop")
        again = await tools.call("repo.read_file", {"path": "src/app.py"}, node_id="loop")

    assert "<repo-rules" in first.text and "<repo-rules" in again.text


async def test_a_reader_that_reads_as_an_orchestrator_gets_the_base_commits_files(
    sandbox: Sandbox, run_id: UUID
) -> None:
    """A hub reads as its orchestrator (6.9); the files are the run's base commit's, whichever
    server answers."""
    rules = folders()
    rules.enter("fix")
    async with open_repo_tools(sandbox, run_id=run_id, task_writers=["fix"], rules=rules) as tools:
        hub = await tools.call("repo.read_file", {"path": "src/app.py"}, node_id="fix")

    assert not hub.is_error and 'path="src/AGENTS.md"' in hub.text

"""`repo.profile` (9.1): the run's profile as the worker's reader gives it, or a fixed text."""

import json
from pathlib import Path
from uuid import uuid4

from mcp import Client

from agentic_sandbox import RepoSource, SandboxManager
from agentic_tools.repo import READ_TOOL_NAMES, build_repo_server
from agentic_tools.repo.profile import NO_PROFILE, ProfileReader, profile_text


async def _call(
    manager: SandboxManager, repos: Path, reader: ProfileReader | None, **arguments: object
) -> tuple[bool | None, str]:
    async with (
        manager.open(uuid4(), RepoSource(url=str(repos / "hello"))) as box,
        Client(build_repo_server(box, profile=reader)) as client,
    ):
        result = await client.call_tool("profile", dict(arguments))
    return result.is_error, "\n".join(c.text for c in result.content if c.type == "text")


async def test_it_returns_the_stored_profile(manager: SandboxManager, repos: Path) -> None:
    async def reader() -> str:
        return profile_text({"sha": "a" * 40, "modules": []}, "A service.", "claude-haiku-5-5")

    is_error, text = await _call(manager, repos, reader)

    assert not is_error
    assert json.loads(text) == {
        "summary": "A service.",
        "summary_model": "claude-haiku-5-5",
        "facts": {"sha": "a" * 40, "modules": []},
    }


async def test_it_says_so_when_there_is_no_profile(manager: SandboxManager, repos: Path) -> None:
    async def none() -> None:
        return None

    assert await _call(manager, repos, none) == (False, NO_PROFILE)
    assert await _call(manager, repos, None) == (False, NO_PROFILE)


async def test_it_takes_no_argument_but_its_intent(manager: SandboxManager, repos: Path) -> None:
    async def reader() -> str:
        return "{}"

    assert (await _call(manager, repos, reader, description="Learn the stack"))[0] is False
    assert (await _call(manager, repos, reader, path="x"))[0] is True


def test_it_is_a_read_tool() -> None:
    assert "repo.profile" in READ_TOOL_NAMES

"""17.1: the fake GitHub App's token is refused by GitHub, so a run on a repo outside the fake
organisation is cloned anonymously."""

from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest

from agentic_github import FAKE_ACCOUNT, FakeGithubApp
from agentic_tools.github import GithubTarget
from agentic_worker.main import Worker, _clone_token  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    ("full_name", "has_token"),
    [(f"{FAKE_ACCOUNT}/docs-demo", True), ("pypa/sampleproject", False)],
)
async def test_the_fake_app_s_token_is_used_only_for_its_own_repos(
    full_name: str, has_token: bool
) -> None:
    app = FakeGithubApp(api_base_url="")
    stub = cast(Worker, SimpleNamespace(github=app))
    target = GithubTarget(installation_id=1, full_name=full_name)

    token = await _clone_token(stub, uuid4(), target)

    assert (token is not None) == has_token

"""`build.test` on a `node:test` repo in the real sandbox image (13.11): per-test results from the
JUnit reporter and coverage of the changed lines from c8 (the image's, offline), in job containers
on network `none`. Needs Docker. The restore needs the npm egress proxy, but the repo has no
dependencies. Jest and Vitest need a lockfile and their packages from the registry, so their flags
were run for real in the spike (`specs/2026-11-29-node-coverage-per-test/findings.md`).

Run this file by itself: never `packages/sandbox/tests` as a whole (its sweep test removes other
stacks' sandboxes)."""

from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import UUID, uuid4

import docker
import pytest
from docker.errors import DockerException
from mcp import Client

from agentic_runtime import ReadableWriter, ReadableWriters
from agentic_sandbox import RepoSource, Sandbox, add_worktree, branch_name
from agentic_sandbox.docker_backend import DockerSandboxManager
from agentic_sandbox.testing import EgressForTests, ensure_sandbox_image, make_repo, registry_egress
from agentic_tools.build import build_build_server

pytestmark = pytest.mark.integration

BASE = {
    "package.json": '{"name":"calc","version":"1.0.0","scripts":{"test":"node --test"}}\n',
    "package-lock.json": (
        '{"name":"calc","version":"1.0.0","lockfileVersion":3,"requires":true,'
        '"packages":{"":{"name":"calc","version":"1.0.0"}}}\n'
    ),
    "calc.js": "exports.add = (a, b) => {\n  return a + b;\n};\n",
    "calc.test.js": (
        'const test = require("node:test");\nconst assert = require("node:assert");\n'
        'const { add } = require("./calc");\n'
        'test("AC-001 adds", () => assert.equal(add(1, 2), 3));\n'
    ),
}
# The change: `double` (lines 4-6) is run by AC-002's test, which cannot load on the base;
# `triple` (lines 7-9) is run by no test.
CALC_AFTER = (
    "exports.add = (a, b) => {\n  return a + b;\n};\n"
    "exports.double = (x) => {\n  return x * 2;\n};\n"
    "exports.triple = (x) => {\n  return x * 3;\n};\n"
)
TESTS_AFTER = (
    BASE["calc.test.js"] + 'const { double } = require("./calc");\n'
    'test("AC-002 doubles", () => assert.equal(double(2), 4));\n'
)


@pytest.fixture(scope="module")
def client() -> Iterator[docker.DockerClient]:
    try:
        client = docker.from_env()
        client.ping()
    except DockerException:
        pytest.skip("no Docker daemon")
    ensure_sandbox_image(client)
    yield client
    client.close()


@pytest.fixture(scope="module")
def npm(client: docker.DockerClient) -> Iterator[EgressForTests]:
    with registry_egress(client, "npm") as proxy:
        yield proxy


@pytest.fixture(scope="module")
def run_id() -> UUID:
    return uuid4()


@pytest.fixture(scope="module")
async def sandbox(
    client: docker.DockerClient,
    npm: EgressForTests,
    run_id: UUID,
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncIterator[Sandbox]:
    repos = tmp_path_factory.mktemp("repos")
    make_repo(repos / "app", BASE)
    manager = DockerSandboxManager(client, egress={"npm": npm.egress}, local_root=repos)
    async with manager.open(run_id, RepoSource(url=str(repos / "app"))) as box:
        tree = await add_worktree(box, run_id, "writer")
        write = f"printf %s '{CALC_AFTER}' > calc.js && printf %s '{TESTS_AFTER}' > calc.test.js"
        done = await tree.exec(
            [
                "sh",
                "-c",
                f"{write} && git add -A && git -c user.name=t -c user.email=t@e.invalid "
                "-c commit.gpgsign=false commit -q -m change",
            ]
        )
        assert done.exit_code == 0, done.stderr
        yield box


async def call(sandbox: Sandbox, run_id: UUID, **arguments: Any) -> dict[str, Any]:
    readable = ReadableWriters(lambda node: branch_name(run_id, node))
    readable.set([ReadableWriter("writer", "writer")], known=("writer",))
    async with Client(build_build_server(sandbox, readable=readable)) as client:
        result = await client.call_tool(
            "test", {"node": "writer", "ecosystems": ["node"], **arguments}
        )
    assert not result.is_error, result.content
    (check,) = (result.structured_content or {})["checks"]  # pyright: ignore[reportUnknownVariableType]
    return check  # pyright: ignore[reportUnknownVariableType]


@pytest.fixture(scope="module")
async def change(sandbox: Sandbox, run_id: UUID) -> dict[str, Any]:
    return await call(sandbox, run_id, coverage=True, select=["AC-001", "AC-002", "AC-003"])


async def test_the_change_run_reports_cases_and_counts(change: dict[str, Any]) -> None:
    assert (change["status"], change["passed"], change["failed"]) == ("passed", 2, 0)
    cases = {c["ids"][0]: c for c in change["cases"]}
    assert set(cases) == {"AC-001", "AC-002"}  # AC-003 has no test
    assert cases["AC-002"]["status"] == "passed"


async def test_c8_counts_the_changed_lines_by_hand(change: dict[str, Any]) -> None:
    # Changed: calc.js lines 4-9. `double`'s statement (4-6) runs; `triple`'s (7-9) runs only its
    # definition line, its body (8) never does.
    coverage = change["coverage"]
    assert change["coverage_reason"] is None
    [file] = coverage["files"]
    assert file["path"] == "calc.js"
    assert file["uncovered"] == [[8, 8]]
    assert coverage["covered"] < coverage["changed"]


async def test_on_the_base_a_new_test_that_cannot_load_is_not_a_pass(
    sandbox: Sandbox, run_id: UUID
) -> None:
    base = await call(sandbox, run_id, on="base", select=["AC-001", "AC-002"])

    passed = {c["ids"][0] for c in base["cases"] if c["status"] == "passed"}
    assert "AC-002" not in passed

"""`build.smoke` on a scripted sandbox (13.10): the network each job gets, the timeout, a missing
script, a failing exit, and the output tail (capped, redacted). The real job runs in
`test_build_docker.py`'s family and is recorded in the phase's findings."""

import json
from collections.abc import Mapping, Sequence

import pytest

from agentic_sandbox import ExecResult, JobNetwork
from agentic_tools.build import BuildLimits, smoke_modules
from agentic_tools.build.smoke import MAX_TAIL, NOT_FOUND_CODE, smoke_path, tail_of
from agentic_tools.build.tests import criterion_ids, is_criterion_id

STAGING = "/workspace/.incoming"
NODE = {"package.json": json.dumps({"scripts": {}}), "package-lock.json": "{}"}


class SmokeSandbox:
    workdir = f"{STAGING}/tree"
    staging_dir = STAGING

    def __init__(
        self,
        modules: Mapping[str, Mapping[str, str]],
        smoked: ExecResult,
        *,
        restore: ExecResult | None = None,
    ) -> None:
        self.modules = modules
        self.smoked = smoked
        self.restore = restore or ExecResult(0, "::packages:: 3\n", "")
        self.job_networks: frozenset[JobNetwork] = frozenset({"none", "npm", "pypi"})
        self.jobs: list[tuple[JobNetwork, list[str], float]] = []

    async def exec(
        self, argv: Sequence[str], *, timeout_s: float = 30.0, cwd: str | None = None
    ) -> ExecResult:
        if argv[0] == "rm":
            return ExecResult(0, "", "")
        step = argv[3]
        if step == "modules":
            listing = "".join(f"./{m}/package.json\n".replace("./././", "./") for m in self.modules)
            listing = "".join(
                "./package.json\n" if m == "." else f"./{m}/package.json\n" for m in self.modules
            )
            return ExecResult(0, f"{listing}::dirs::\n", "")
        if step == "describe":
            module, marker = argv[4], argv[5]
            out = "".join(f"{marker} {n}\n{t}\n" for n, t in self.modules[module].items())
            return ExecResult(0, out, "")
        return ExecResult(0, "", "")

    async def put_file(self, data: bytes) -> str:
        return f"{STAGING}/staged"

    async def run_job(
        self,
        argv: Sequence[str],
        *,
        network: JobNetwork,
        cwd: str,
        timeout_s: float,
        env: Mapping[str, str] | None = None,
    ) -> ExecResult:
        self.jobs.append((network, list(argv), timeout_s))
        if argv[3] == "smoke":
            return self.smoked
        return self.restore if network != "none" else ExecResult(0, "", "")


async def test_a_passing_script_reports_passed_and_ran_with_no_network() -> None:
    box = SmokeSandbox({".": NODE}, ExecResult(0, "ok\n", ""))

    result = await smoke_modules(box, "init.sh", ".", BuildLimits(smoke_s=42))  # type: ignore[arg-type]

    assert (result.status, result.exit_code, result.reason) == ("passed", 0, None)
    assert result.output_tail == "ok\n"
    [(network, argv, timeout)] = [j for j in box.jobs if j[1][3] == "smoke"]
    assert (network, argv[4], timeout) == ("none", "init.sh", 42)
    # The restore is the only job that had a network, and it came first.
    assert box.jobs[0][0] == "npm"


async def test_a_failing_exit_is_a_fixed_reason_with_the_exit_code() -> None:
    box = SmokeSandbox({".": NODE}, ExecResult(1, "", "boom: secret words"))

    result = await smoke_modules(box, "init.sh", ".")  # type: ignore[arg-type]

    assert (result.status, result.exit_code) == ("failed", 1)
    assert result.reason == "smoke failed (exit 1)"
    assert "boom" in result.output_tail  # the tail is data, the reason is ours


async def test_a_missing_script_could_not_run() -> None:
    box = SmokeSandbox({".": NODE}, ExecResult(NOT_FOUND_CODE, "", ""))

    result = await smoke_modules(box, "init.sh", ".")  # type: ignore[arg-type]

    assert (result.status, result.reason, result.exit_code) == (
        "could_not_run",
        "smoke script not found",
        None,
    )


async def test_a_timeout_could_not_run() -> None:
    box = SmokeSandbox({".": NODE}, ExecResult(124, "partial", "timed out after 300 s"))

    result = await smoke_modules(box, "init.sh", ".")  # type: ignore[arg-type]

    assert (result.status, result.reason) == ("could_not_run", "smoke timed out")


async def test_a_restore_that_fails_is_could_not_run_and_the_script_never_runs() -> None:
    box = SmokeSandbox({".": NODE}, ExecResult(0, "", ""), restore=ExecResult(1, "", "E404 x"))

    result = await smoke_modules(box, "init.sh", ".")  # type: ignore[arg-type]

    assert result.status == "could_not_run"
    assert result.reason and "restore" in result.reason
    assert not [j for j in box.jobs if j[1][3] == "smoke"]


def test_the_tail_is_capped_to_the_end_of_the_output() -> None:
    out = "x" * 10_000 + "THE END"

    tail = tail_of(out, "")

    assert len(tail.encode()) <= MAX_TAIL
    assert tail.endswith("THE END")


def test_tokens_are_taken_out_of_the_tail() -> None:
    text = "pushing with ghp_abcdefghijklmnopqrstuvwxyz0123456789 and Bearer abcdefghijklmnopqrstuv"

    tail = tail_of(text, "")

    assert "ghp_" not in tail
    assert "abcdefghijklmnopqrstuv" not in tail
    assert "[REDACTED]" in tail


@pytest.mark.parametrize("script", ["init.sh", "scripts/smoke.sh", "./init.sh"])
def test_a_plain_relative_path_is_accepted(script: str) -> None:
    assert smoke_path(script) is not None


@pytest.mark.parametrize("script", ["", "/etc/passwd", "../init.sh", "a b.sh", "a;b", "a\\b.sh"])
def test_anything_else_is_refused(script: str) -> None:
    assert smoke_path(script) is None


def test_a_feature_id_links_a_test_like_a_criterion_id() -> None:
    assert criterion_ids("test_f_001_adds") == ["F-001"]
    assert criterion_ids("test_AC_002_and_F003") == ["AC-002", "F-003"]
    assert criterion_ids("test_SAFE_001") == []  # `F` must be a token of its own
    assert is_criterion_id("F-001")
    assert not is_criterion_id("F-1")


def test_the_script_text_is_placed_in_the_tree_and_replaces_a_committed_file(
    tmp_path: object,
) -> None:
    import subprocess
    from pathlib import Path

    from agentic_tools.build.server import PLACE_SMOKE

    tree = Path(str(tmp_path)) / "tree"
    (tree / "scripts").mkdir(parents=True)
    (tree / "scripts" / "smoke.sh").write_text("old", encoding="utf-8")
    staged = Path(str(tmp_path)) / "staged"
    staged.write_text("echo new", encoding="utf-8")

    done = subprocess.run(
        ["sh", "-c", PLACE_SMOKE, "place", str(staged), "scripts/smoke.sh"], cwd=tree, check=False
    )

    assert done.returncode == 0
    assert (tree / "scripts" / "smoke.sh").read_text(encoding="utf-8") == "echo new"
    assert not staged.exists()

"""17.1: the one-command script, with `docker compose` stubbed."""

import subprocess
from pathlib import Path
from typing import Any

import golden_eval
import pytest


class FakeStack(golden_eval.Stack):
    def __init__(
        self,
        *,
        running: str = "postgres\nredis\napi\nworker\n",
        runtime: str = "claude",
        active: str = "",
        code: int = 0,
    ) -> None:
        self.running, self.runtime, self.active, self.code = running, runtime, active, code
        self.calls: list[tuple[str, ...]] = []
        self.started: tuple[str, ...] = ()

    def run(self, *args: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        out = ""
        if args[0] == "ps":
            out = self.running
        elif "printenv" in args:
            out = f"{self.runtime}\n"
        elif "postgres" in args and "exec" in args:
            out = self.active
        elif args[0] == "cp":
            written = Path(args[2])
            (written / "report.json").write_text("{}", encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, out, "")

    def start(self, *args: str) -> Any:
        self.started = args
        code = self.code

        class Done:
            def wait(self, timeout: float | None = None) -> int:
                return code

        return Done()

    def did(self, *first: str) -> bool:
        return any(call[: len(first)] == first for call in self.calls)


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv(golden_eval.TOKEN_ENV, raising=False)

    def call(stack: FakeStack, *argv: str) -> int:
        return golden_eval.main([*argv, "--out", str(tmp_path / "out")], stack)

    return call


def test_it_rebuilds_and_runs_the_set_in_the_worker(run: Any) -> None:
    stack = FakeStack(code=1)

    assert run(stack, "fast", "--cases", "docs-*") == 1  # the runner's exit code

    assert stack.did("build")
    assert stack.did("up", "-d", "--wait", "api", "worker")
    command = stack.started
    assert command[:3] == ("exec", "-T", "worker")
    assert command[command.index("--set") + 1] == "fast"
    assert command[command.index("--cases") + 1] == "docs-*"
    assert command[command.index("--root") + 1] == "/evals"
    assert "--update-baseline" not in command


def test_no_build_leaves_the_containers_alone(run: Any) -> None:
    stack = FakeStack(active="abc running\n")
    assert run(stack, "full", "--no-build") == 0
    assert not stack.did("build") and not stack.did("up")


def test_active_runs_stop_a_restart_without_a_terminal(
    run: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    stack = FakeStack(active="1234 waiting\n")

    assert run(stack, "fast") == 2

    assert not stack.did("build") and stack.started == ()
    out = capsys.readouterr()
    assert "1234 waiting" in out.out and "--no-build" in out.err
    assert run(FakeStack(active="1234 waiting\n"), "fast", "--yes") == 0


def test_no_answer_to_the_question_restarts_nothing(
    run: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Git Bash on Windows: `</dev/null` is NUL, which counts as a terminal and has no line.
    def no_line(prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", no_line)
    stack = FakeStack(active="1234 waiting\n")

    assert run(stack, "fast") == 2

    assert not stack.did("build") and stack.started == ()
    assert "--no-build" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("stack", "message"),
    [
        (FakeStack(running="postgres\nredis\n"), "not up (api, worker not running)"),
        (FakeStack(runtime="fake"), "AGENTIC_RUNTIME=claude"),
        (FakeStack(runtime=""), "AGENTIC_RUNTIME=claude"),
    ],
)
def test_a_stack_that_cannot_run_the_cases_is_said_clearly(
    run: Any, capsys: pytest.CaptureFixture[str], stack: FakeStack, message: str
) -> None:
    assert run(stack, "fast") == 2
    assert message in capsys.readouterr().err
    assert stack.started == ()


def test_the_token_is_passed_by_name_only(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(golden_eval.TOKEN_ENV, "gho_secret_value")
    stack = FakeStack()
    assert run(stack, "fast", "--no-build") == 0
    assert golden_eval.TOKEN_ENV in stack.started
    assert not any("gho_secret_value" in part for part in stack.started)


def test_an_interrupt_is_passed_into_the_container(run: Any) -> None:
    class Interrupted(FakeStack):
        def start(self, *args: str) -> Any:
            waits = iter([subprocess.TimeoutExpired("x", 1), KeyboardInterrupt(), None])

            class Running:
                def wait(self, timeout: float | None = None) -> int:
                    assert timeout is not None  # a wait without one ignores Ctrl+C on Windows
                    if (stop := next(waits)) is not None:
                        raise stop
                    return 130

            return Running()

    stack = Interrupted()
    assert run(stack, "fast", "--no-build") == 130
    assert any("kill -INT" in part for call in stack.calls for part in call)


def test_out_keeps_what_the_script_did_not_write(run: Any, tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "notes.txt").write_text("mine", encoding="utf-8")
    assert run(FakeStack(), "fast", "--no-build") == 0
    assert (out / "notes.txt").read_text(encoding="utf-8") == "mine"


def test_only_update_baseline_writes_into_evals(
    run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(golden_eval, "ROOT", tmp_path)

    class Writing(FakeStack):
        def run(self, *args: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
            done = super().run(*args, capture=capture)
            if args[0] == "cp":
                folder = Path(args[2]) / "evals" / "generate-docs"
                folder.mkdir(parents=True)
                (folder / "baseline.json").write_text("{}", encoding="utf-8")
            return done

    assert run(Writing(), "fast", "--no-build") == 0
    assert not (tmp_path / "evals").exists()
    stack = Writing()
    assert run(stack, "fast", "--no-build", "--update-baseline") == 0
    assert "--update-baseline" in stack.started
    assert (tmp_path / "evals" / "generate-docs" / "baseline.json").is_file()


def test_out_at_the_repo_root_leaves_evals_alone(
    run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = tmp_path / "evals" / "architect" / "baseline.json"
    kept.parent.mkdir(parents=True)
    kept.write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert golden_eval.main(["fast", "--no-build", "--out", "."], FakeStack()) == 0

    assert kept.exists() and (tmp_path / "report.json").exists()


def test_a_relative_out_is_the_caller_s_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert golden_eval.parse_args(["fast", "--out", "r"]).out == tmp_path.resolve() / "r"


def test_the_images_a_run_uses_are_rebuilt(run: Any) -> None:
    stack = FakeStack()
    assert run(stack, "fast") == 0
    assert stack.did("build", "sandbox-image", "egress-proxy", "api", "worker")


def test_a_run_that_leaves_no_report_is_not_a_success(run: Any) -> None:
    class NothingWritten(FakeStack):
        def run(self, *args: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
            if args[0] == "cp":
                return subprocess.CompletedProcess(args, 1, "", "no such file")
            return super().run(*args, capture=capture)

    assert run(NothingWritten(), "fast", "--no-build") == 1


def test_every_proxy_runs_the_rebuilt_image(run: Any) -> None:
    stack = FakeStack()
    assert run(stack, "fast") == 0
    proxies = ("egress-proxy", "egress-proxy-npm", "egress-proxy-pypi")
    assert stack.did("up", "-d", "--wait", "api", "worker", *proxies)


def test_judge_runs_in_the_worker_as_it_is(run: Any) -> None:
    stack = FakeStack()

    assert run(stack, "judge", "--case", "docs-x", "--run", "abc", "--repeat", "5") == 0

    assert not stack.did("build") and not stack.did("up")
    (command,) = [c for c in stack.calls if "judge" in c and "exec" in c]
    assert command[command.index("--case") + 1 :] == ("docs-x", "--run", "abc", "--repeat", "5")
    assert command[command.index("--root") + 1] == "/evals"


def test_the_judge_flags_are_passed_on(run: Any) -> None:
    stack = FakeStack()
    assert run(stack, "fast", "--no-build", "--no-judge") == 0
    assert "--no-judge" in stack.started
    assert run(stack, "fast", "--no-build", "--judge-provider", "claude") == 0
    assert stack.started[stack.started.index("--judge-provider") + 1] == "claude"


def test_a_baseline_without_the_judge_restarts_nothing(run: Any) -> None:
    stack = FakeStack()
    assert run(stack, "full", "--no-judge", "--update-baseline") == 2
    assert stack.calls == []


def test_the_judge_s_files_replace_that_case_s_earlier_ones(tmp_path: Path) -> None:
    out, scratch = tmp_path / "out", tmp_path / "scratch"
    for folder in (out / "judge", scratch / "judge"):
        folder.mkdir(parents=True)
    for name in ("one.md", "two.md", "other.md"):
        (out / "judge" / name).write_text("old", encoding="utf-8")
    (scratch / "judge" / "two.md").write_text("new", encoding="utf-8")
    report = tmp_path / "report.json"
    report.write_text('{"results": [{"case": "one"}, {"case": "two"}]}', encoding="utf-8")

    golden_eval.forget_judgements(out, report)
    golden_eval.copy_judge(scratch, out)

    written = {p.name: p.read_text(encoding="utf-8") for p in (out / "judge").iterdir()}
    assert written == {"two.md": "new", "other.md": "old"}

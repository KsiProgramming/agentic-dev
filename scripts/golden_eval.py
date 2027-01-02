"""Run the golden cases on the local stack and score them (17.1).

    uv run python scripts/golden_eval.py fast
    uv run python scripts/golden_eval.py full --cases 'audit-*'
    uv run python scripts/golden_eval.py judge --case docs-sampleproject --run <run id>

The cases run on the stack's own worker, inside its container, on a real provider
(`AGENTIC_RUNTIME=claude`, Copilot by default). The script rebuilds and restarts the API and
worker from the working tree first (`--no-build` skips it), asking before it does when runs are
active. Each run stays in a workspace of its own, can be read in the console, and is cancelled at
its first write gate: nothing is pushed. The report is copied to `golden-out/`;
`--update-baseline` also writes the recordings, baselines and history into `evals/`. A judge
scores each case's output against `evals/<template>/rubric.json` (17.2; `--no-judge` skips it),
and what it read and answered is in `golden-out/judge/`.

`judge` asks the judge again about runs already stored, on the containers as they are: `--repeat`,
`--spoil` and `--sheet` are passed to `agentic_worker.golden_eval judge`.

See `docs/operations/golden-cases.md`.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN_ENV = "AGENTIC_EVAL_COPILOT_TOKEN"
SERVICES = ("postgres", "redis", "api", "worker")
PROXIES = ("egress-proxy", "egress-proxy-npm", "egress-proxy-pypi")
# Paths inside the worker container.
REMOTE_OUT = "/tmp/golden-out"
PID_FILE = "/tmp/golden-eval.pid"
# `judge`'s own, so that it never empties the folder of an evaluation that is running.
REMOTE_JUDGE_OUT = "/tmp/golden-judge"
POLL_S = 1.0
ACTIVE_RUNS = (
    'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select id || chr(32) || status from runs '
    "where status in ('queued', 'running', 'waiting') order by created_at\""
)


class Stack:
    """The compose stack of this checkout."""

    def run(self, *args: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "compose", *args],
            cwd=ROOT,
            capture_output=capture,
            text=True,
            encoding="utf-8",
        )

    def start(self, *args: str) -> "subprocess.Popen[bytes]":
        """In a process group of its own, so an interrupt reaches this script alone, which
        passes it on to the process inside the container."""
        command = ["docker", "compose", *args]
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP
            return subprocess.Popen(command, cwd=ROOT, creationflags=flags)
        return subprocess.Popen(command, cwd=ROOT, start_new_session=True)


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    return done.stdout.strip()


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def check_stack(stack: Stack) -> str | None:
    """Why the stack cannot run the cases, or None."""
    listed = stack.run("ps", "--status", "running", "--services")
    if listed.returncode != 0:
        return f"docker compose failed: {listed.stderr.strip()}"
    down = [s for s in SERVICES if s not in listed.stdout.split()]
    if down:
        return f"the stack is not up ({', '.join(down)} not running): docker compose up -d"
    runtime = stack.run("exec", "-T", "worker", "printenv", "AGENTIC_RUNTIME").stdout.strip()
    if runtime != "claude":
        return (
            "the stack's agents are not on a real provider: set AGENTIC_RUNTIME=claude in .env "
            "and restart the worker (docker compose up -d worker)"
        )
    return None


def confirm_restart(stack: Stack, assume_yes: bool) -> str | None:
    """Why the API and worker must not be restarted now, or None. Asks when runs are active."""
    found = stack.run("exec", "-T", "postgres", "sh", "-c", ACTIVE_RUNS)
    if found.returncode != 0:
        return f"the active runs could not be listed: {found.stderr.strip()}"
    active = found.stdout.split("\n")
    active = [line for line in active if line.strip()]
    if not active or assume_yes:
        return None
    print(f"{len(active)} run(s) are active and the API and worker are about to restart:")
    for line in active[:10]:
        print(f"  {line}")
    if not sys.stdin.isatty():
        return "not restarting with active runs: pass --no-build, or --yes to restart anyway"
    try:
        answer = input("Restart anyway? [y/N] ")
    except EOFError:  # NUL on Windows passes for a terminal and has no line to read
        print()
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        return "not restarted; pass --no-build to run on the containers as they are"
    return None


def exec_args(args: argparse.Namespace) -> list[str]:
    command = ["exec", "-T"]
    if os.environ.get(TOKEN_ENV):
        command += ["-e", TOKEN_ENV]  # by name: the value never appears on a command line
    command += ["worker", "python", "-m", "agentic_worker.golden_eval", "live"]
    command += ["--root", "/evals", "--set", args.set, "--cases", args.cases]
    command += ["--provider", args.provider, "--out", REMOTE_OUT, "--pid-file", PID_FILE]
    if args.no_judge:
        command.append("--no-judge")
    if args.judge_provider:
        command += ["--judge-provider", args.judge_provider]
    if commit := git("rev-parse", "HEAD"):
        command += ["--commit", commit]
    if git("status", "--porcelain"):
        command.append("--dirty")
    if args.connection:
        command += ["--connection", args.connection]
    if args.source_workspace:
        command += ["--source-workspace", args.source_workspace]
    if args.update_baseline:
        command.append("--update-baseline")
    if args.accept:
        command += ["--accept", args.accept]
    return command


def evaluate(stack: Stack, args: argparse.Namespace) -> int:
    """Run the evaluation and return its exit code. Ctrl+C is passed to the process inside the
    container, which cancels its run; a second one stops waiting for it."""
    process = stack.start(*exec_args(args))
    interrupted = signalled = False
    while True:
        try:
            if interrupted and not signalled:  # the process may not have written its id yet
                kill = f"kill -INT $(cat {PID_FILE})"
                signalled = stack.run("exec", "-T", "worker", "sh", "-c", kill).returncode == 0
            # In steps: a wait without a timeout cannot be interrupted on Windows.
            code = process.wait(timeout=POLL_S)
            return 130 if interrupted else code
        except subprocess.TimeoutExpired:
            continue
        except KeyboardInterrupt:
            if interrupted:
                process.kill()
                return 130
            interrupted = True
            print("interrupting: the current run is being cancelled ...", file=sys.stderr)


def copy_out(stack: Stack, out: Path, update_baseline: bool) -> bool:
    """Whether there was a report to copy."""
    out.mkdir(parents=True, exist_ok=True)
    # Only the two files this script writes: `--out` may name a folder that holds other things,
    # the repo's root and its `evals/` among them.
    names = ("report.json", "summary.md")
    for name in names:
        (out / name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        copied = stack.run("cp", f"worker:{REMOTE_OUT}/.", scratch)
        found = [name for name in names if (Path(scratch) / name).is_file()]
        if copied.returncode != 0 or "report.json" not in found:
            print("no report was written", file=sys.stderr)
            return False
        for name in found:
            shutil.copyfile(Path(scratch) / name, out / name)
        forget_judgements(out, out / "report.json")
        copy_judge(Path(scratch), out)
        print(f"report: {out / 'report.json'}")
        written = Path(scratch) / "evals"
        if update_baseline and written.is_dir():
            shutil.copytree(written, ROOT / "evals", dirs_exist_ok=True)
            print("recordings, baselines and history written to evals/: review and commit them")
    return True


def forget_judgements(out: Path, report: Path) -> None:
    """Drop the judge's files of the report's cases from an earlier evaluation, which would
    otherwise be read as this one's."""
    for result in json.loads(report.read_text(encoding="utf-8")).get("results", []):
        (out / "judge" / f"{Path(str(result.get('case'))).name}.md").unlink(missing_ok=True)


def copy_judge(scratch: Path, out: Path) -> None:
    """What each judge received and answered, and the scoring sheet."""
    for written in sorted((scratch / "judge").glob("*.md")):
        (out / "judge").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(written, out / "judge" / written.name)
    if (scratch / "sheet.md").is_file():
        shutil.copyfile(scratch / "sheet.md", out / "sheet.md")
        print(f"scoring sheet: {out / 'sheet.md'}")


def judge(stack: Stack, argv: Sequence[str]) -> int:
    """`judge`, inside the worker as it is: it creates no run and restarts nothing."""
    parser = argparse.ArgumentParser(prog="golden_eval.py judge", add_help=False)
    parser.add_argument("--out", type=lambda p: Path(p).resolve(), default=ROOT / "golden-out")
    args, rest = parser.parse_known_args(argv)
    stack.run("exec", "-T", "worker", "rm", "-rf", REMOTE_JUDGE_OUT)
    command = ["exec", "-T", "worker", "python", "-m", "agentic_worker.golden_eval", "judge"]
    command += ["--root", "/evals", "--out", REMOTE_JUDGE_OUT, *rest]
    code = stack.run(*command, capture=False).returncode
    with tempfile.TemporaryDirectory() as scratch:
        if stack.run("cp", f"worker:{REMOTE_JUDGE_OUT}/.", scratch).returncode == 0:
            args.out.mkdir(parents=True, exist_ok=True)
            copy_judge(Path(scratch), args.out)
    return code


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("set", choices=["fast", "full"])
    parser.add_argument("--cases", default="*", help="a glob of case ids; default all of the set")
    parser.add_argument("--no-build", action="store_true", help="do not rebuild api and worker")
    parser.add_argument("--yes", action="store_true", help="restart even with active runs")
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument("--accept", help="why a worse case is written anyway")
    parser.add_argument("--no-judge", action="store_true", help="do not ask the judge")
    parser.add_argument("--judge-provider", choices=["copilot", "claude"])
    parser.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    parser.add_argument("--connection", help="the personal Copilot connection to use")
    parser.add_argument(
        "--source-workspace",
        help="the workspace whose Copilot and GitHub connections are used; default Default",
    )
    # Resolved here: `docker compose` runs from the repo's root, not the caller's folder.
    parser.add_argument("--out", type=lambda p: Path(p).resolve(), default=ROOT / "golden-out")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, stack: Stack | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    stack = stack or Stack()
    if argv[:1] == ["judge"]:
        if problem := check_stack(stack):
            return fail(problem)
        return judge(stack, argv[1:])
    args = parse_args(argv)
    if args.no_judge and args.update_baseline:
        return fail("--update-baseline needs the judge: drop --no-judge")
    if problem := check_stack(stack):
        return fail(problem)
    if not args.no_build:
        if problem := confirm_restart(stack, args.yes):
            return fail(problem)
        for step in (
            ("build", "sandbox-image", "egress-proxy", "api", "worker"),
            # The proxies are named so that each runs the image just built.
            ("up", "-d", "--wait", "api", "worker", *PROXIES),
        ):
            if stack.run(*step, capture=False).returncode != 0:
                return fail(f"docker compose {step[0]} failed")
    stack.run("exec", "-T", "worker", "rm", "-rf", REMOTE_OUT, PID_FILE)
    code = evaluate(stack, args)
    if not copy_out(stack, args.out, args.update_baseline) and code == 0:
        return 1  # nothing to show for it: a nightly must not be green
    return code


if __name__ == "__main__":
    sys.exit(main())

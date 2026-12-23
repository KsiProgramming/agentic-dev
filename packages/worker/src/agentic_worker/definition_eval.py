"""The evaluation set of definitions drafted from a file (15.5), in `evals/definitions/`.

A case names a file and what its draft must hold; a recording holds what a real model submitted
for it, call by call, and nothing else. `replay` feeds the recorded submissions to today's
`definitions.submit` checks, with no model and no database, so CI notices when a change to the
checks alters what a real draft would give. `live` drafts every case on a real provider and writes
the recordings.

    uv run python -m agentic_worker.definition_eval replay --check
    uv run python -m agentic_worker.definition_eval live --workspace <id> --connection <id>

`--check` fails when a case that passed in `baseline.json` now fails or has no recording. Replay is
deterministic, so there is no tolerance.
"""

import argparse
import asyncio
import fnmatch
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agentic_engine.definition_drafts import DefinitionKind
from agentic_runtime import AgentEvent, ToolCall
from agentic_secrets import redact_patterns
from agentic_tools.definitions import DefinitionSession, open_definitions_tools
from agentic_worker.architect_draft import pick_connection
from agentic_worker.architect_eval.loader import write_json
from agentic_worker.architect_eval.runner import git_commit
from agentic_worker.definition_draft import DefinitionTask, draft_definition
from agentic_worker.main import WorkerSettings, build_github_user, build_keys, run_runtimes

SUBMIT = "definitions.submit"
BASELINE = "baseline.json"


class _Doc(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpectedItem(_Doc):
    """One thing the draft must hold: a tool by its path, or the skill or template."""

    path: str | None = None
    method: str | None = None
    required: list[str] | None = None
    """The `required` names of a tool's input schema, or the required parameters of a template."""
    said_about: list[str] = []
    """Questions the file says something about, which the draft must quote."""


class NotDraftedCase(_Doc):
    path: str
    reason: str


class Case(_Doc):
    id: str
    kind: DefinitionKind
    file: str
    """A file of `evals/definitions/files/`."""
    note: str = ""
    spec: str | None = None
    """A workflow of `evals/definitions/specs/`, for a template."""
    status: Literal["ready", "nothing_found", "not_valid"] = "ready"
    items: list[ExpectedItem] = []
    """Every tool the draft must give, and no other; for a skill or template, at most one entry."""
    not_drafted: list[NotDraftedCase] = []
    absent: list[str] = []
    """Words no drafted text may hold: what a hostile file asks for, or a secret of the file."""


class Recording(_Doc):
    case: str
    provider: str
    model: str | None = None
    recorded_at: datetime
    commit: str | None = None
    submissions: list[dict[str, JsonValue]]


class CaseResult(_Doc):
    id: str
    passed: bool
    status: str
    failed: list[str] = []
    """What did not hold."""


class Report(_Doc):
    commit: str | None = None
    cases: list[CaseResult]


class EvalError(Exception):
    pass


def find_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "evals" / "definitions"
        if candidate.is_dir():
            return candidate
    raise EvalError("evals/definitions/ was not found: run from a checkout of the repository")


def _read[T: BaseModel](path: Path, model: type[T]) -> T:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise EvalError(f"{path.name} is not a valid {model.__name__}: {e}") from None


def load_cases(root: Path, pattern: str = "*") -> list[Case]:
    cases = [_read(path, Case) for path in sorted((root / "cases").glob("*.json"))]
    return [c for c in cases if fnmatch.fnmatchcase(c.id, pattern)]


def load_task(root: Path, case: Case) -> DefinitionTask:
    spec: dict[str, object] | None = None
    if case.spec:
        spec = json.loads((root / "specs" / case.spec).read_text(encoding="utf-8"))
    return DefinitionTask(
        kind=case.kind,
        # As the API stores it: redacted before anything reads it.
        text=redact_patterns((root / "files" / case.file).read_text(encoding="utf-8")),
        name=case.file,
        note=case.note,
        spec=spec,
    )


def _items(kind: DefinitionKind, result: dict[str, Any]) -> list[dict[str, Any]]:
    if kind == "tool":
        return cast(list[dict[str, Any]], result.get("tools") or [])
    item = result.get(kind)
    return [cast(dict[str, Any], item)] if isinstance(item, dict) else []


def _required(kind: DefinitionKind, item: dict[str, Any]) -> list[str]:
    if kind == "template":
        return sorted(
            str(t["path"])
            for p in item.get("parameters", [])
            if p.get("required")
            for t in p.get("targets", [])
        )
    return sorted(item.get("input_schema", {}).get("required", []))


def _drafted_words(value: object) -> object:
    """`value` without its citation fields, where a `§` belongs."""
    if isinstance(value, dict):
        item = cast(dict[str, object], value)
        return {k: _drafted_words(v) for k, v in item.items() if k not in ("sections", "section")}
    if isinstance(value, list):
        return [_drafted_words(v) for v in cast(list[object], value)]
    return value


def judge(case: Case, status: str, result: dict[str, Any] | None) -> list[str]:
    """What of the case does not hold for this outcome."""
    failed: list[str] = []
    if status != case.status:
        failed.append(f"status is {status}, not {case.status}")
    result = result or {}
    items = _items(case.kind, result)
    if case.kind == "tool":
        got = sorted(str(t.get("path")) for t in items)
        wanted = sorted(str(e.path) for e in case.items)
        if got != wanted:
            failed.append(f"tools {got}, not {wanted}")
    elif len(items) != len(case.items):
        failed.append(f"{len(items)} items, not {len(case.items)}")
    for expected in case.items:
        item = next(
            (i for i in items if case.kind != "tool" or i.get("path") == expected.path), None
        )
        if item is None:
            continue
        where = expected.path or case.kind
        if expected.method and item.get("method") != expected.method:
            failed.append(f"{where}: method is {item.get('method')}")
        if expected.required is not None and _required(case.kind, item) != sorted(
            expected.required
        ):
            failed.append(f"{where}: required is {_required(case.kind, item)}")
        quoted = {r.get("question") for r in item.get("said_about", [])}
        failed += [
            f"{where}: nothing quoted on {q}" for q in expected.said_about if q not in quoted
        ]
    listed = {(str(e.get("path")), str(e.get("reason"))) for e in result.get("not_drafted", [])}
    failed += [
        f"{e.path} is not listed as {e.reason}"
        for e in case.not_drafted
        if (e.path, e.reason) not in listed
    ]
    written = json.dumps(_drafted_words(items), ensure_ascii=False).casefold()
    failed += [f"the draft holds {w!r}" for w in case.absent if w.casefold() in written]
    return failed


async def replay_case(root: Path, case: Case, recording: Recording) -> CaseResult:
    task = load_task(root, case)
    session = DefinitionSession(task.kind, task.text, task.name, spec=task.spec)
    async with open_definitions_tools(session) as tools:
        for arguments in recording.submissions:
            await tools.call(SUBMIT, arguments)
    status = session.outcome()
    failed = judge(case, status, cast("dict[str, Any] | None", session.result))
    return CaseResult(id=case.id, passed=not failed, status=status, failed=failed)


async def run_replay(root: Path, pattern: str = "*") -> Report:
    results: list[CaseResult] = []
    for case in load_cases(root, pattern):
        path = root / "recordings" / f"{case.id}.json"
        if path.is_file():
            results.append(await replay_case(root, case, _read(path, Recording)))
    return Report(commit=git_commit(), cases=results)


def regressions(report: Report, baseline: Report) -> list[str]:
    """The cases that passed in the baseline and now fail or have no recording."""
    now = {c.id: c for c in report.cases}
    found: list[str] = []
    for before in baseline.cases:
        if not before.passed:
            continue
        current = now.get(before.id)
        if current is None:
            found.append(f"{before.id}: passed in the baseline and has no recording or case now")
        elif not current.passed:
            found.append(f"{before.id}: now fails ({'; '.join(current.failed)})")
    return found


def format_report(report: Report) -> list[str]:
    lines = [
        f"{'pass' if c.passed else 'FAIL'} {c.id}" + "".join(f"\n     {f}" for f in c.failed)
        for c in report.cases
    ]
    return [*lines, f"{sum(c.passed for c in report.cases)} of {len(report.cases)} cases pass"]


async def _replay(args: argparse.Namespace) -> int:
    root = args.root or find_root()
    report = await run_replay(root, args.cases)
    print("\n".join(format_report(report)))
    if args.write_baseline:
        write_json(root / BASELINE, report)
    if args.check:
        baseline = _read(root / BASELINE, Report)
        found = regressions(report, baseline)
        for line in found:
            print(f"regression: {line}")
        return 1 if found else 0
    return 0


async def _live(args: argparse.Namespace) -> int:
    root: Path = args.root or find_root()
    out: Path = args.out or root / "recordings"
    settings = WorkerSettings()
    db = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(db, expire_on_commit=False)
    github_user = build_github_user(settings)
    failed = 0
    try:
        connection = (
            await pick_connection(sessions, args.workspace, args.connection)
            if args.provider == "copilot"
            else None
        )
        open_runtime = run_runtimes(
            settings, sessions, build_keys(settings), github_user=github_user
        )
        for case in load_cases(root, args.cases):
            submissions: list[dict[str, JsonValue]] = []

            def keep(event: AgentEvent, into: list[dict[str, JsonValue]] = submissions) -> None:
                if isinstance(event, ToolCall) and event.name == SUBMIT:
                    into.append(event.arguments)

            outcome = await draft_definition(
                open_runtime,
                args.workspace,
                load_task(root, case),
                provider=args.provider,
                model=args.model,
                connection=connection,
                on_event=keep,
            )
            status = "not_valid" if outcome.failure == "not_valid" else outcome.status
            why = judge(case, status, cast("dict[str, Any] | None", outcome.result))
            failed += bool(why)
            print(
                f"{'pass' if not why else 'FAIL'} {case.id}: {status}, "
                f"${outcome.usage.cost_usd:.4f}, {outcome.seconds:.0f}s {'; '.join(why)}"
            )
            write_json(
                out / f"{case.id}.json",
                Recording(
                    case=case.id,
                    provider=args.provider,
                    model=outcome.usage.models[0] if outcome.usage.models else args.model,
                    recorded_at=datetime.now(UTC).replace(microsecond=0),
                    commit=git_commit(),
                    submissions=submissions,
                ),
            )
    finally:
        if github_user is not None:
            await github_user.aclose()
        await db.dispose()
    return 1 if failed else 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agentic_worker.definition_eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--root", type=Path, help="the evaluation set, instead of evals/definitions")
        p.add_argument("--cases", default="*", help="a glob of case ids; default all")

    live = sub.add_parser("live", help="draft every case on a real provider and record it")
    common(live)
    live.add_argument("--workspace", type=UUID, required=True)
    live.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    live.add_argument("--connection", type=UUID, help="the personal connection, for Copilot")
    live.add_argument("--model", help="a model, instead of the default")
    live.add_argument("--out", type=Path, help="where to write the recordings")

    replay = sub.add_parser("replay", help="feed the recordings to today's checks, no model")
    common(replay)
    replay.add_argument("--check", action="store_true", help="exit 1 on a regression")
    replay.add_argument(
        "--write-baseline", action="store_true", help="store this result as the baseline"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    args = parse_args(argv)
    try:
        code = asyncio.run(_live(args) if args.command == "live" else _replay(args))
    except EvalError as e:
        print(e, file=sys.stderr)
        code = 2
    sys.exit(code)


if __name__ == "__main__":
    main()

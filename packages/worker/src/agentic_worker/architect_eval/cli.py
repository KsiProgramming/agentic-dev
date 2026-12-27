"""The Architect evaluation on the command line (9.10).

    uv run python -m agentic_worker.architect_eval live --provider copilot --out eval-out/
    uv run python -m agentic_worker.architect_eval replay --check
    uv run python -m agentic_worker.architect_eval report --workspace <id>
    uv run python -m agentic_worker.architect_eval calibrate --workspace <id>

`live` seeds a workspace of its own and drafts every case on a real provider (it needs
`AGENTIC_RUNTIME=claude` and a provider credential: `AGENTIC_EVAL_COPILOT_TOKEN`, or
`--connection <id> --source-workspace <id>` on the dev stack, or `ANTHROPIC_API_KEY` for Claude).
`replay` feeds the recorded batches to today's code, with no model; `--check` exits 1 on a
regression against `evals/architect/baseline.json`. `report` and `calibrate` read a workspace's
stored drafts and runs. A report is printed, and written as JSON with `--out`.
"""

import argparse
import asyncio
import contextlib
import sys
from collections.abc import AsyncGenerator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from agentic_engine.architect_eval import (
    ArchitectEvalCase,
    ArchitectEvalReport,
    CaseResult,
    Metric,
    new_report,
    stored_metrics,
)
from agentic_engine.architect_eval.calibration import Calibration, Floor
from agentic_runtime import Provider
from agentic_store import (
    calibration_data,
    draft_records,
    draft_run_outcomes,
    turn_decisions,
)
from agentic_worker.architect_eval.loader import (
    EvalSetError,
    find_root,
    load_baseline,
    load_cases,
    load_recordings,
)
from agentic_worker.architect_eval.runner import (
    regressions,
    run_live,
    run_replay,
    write_recordings,
)
from agentic_worker.architect_eval.seed import seed_eval_workspace
from agentic_worker.evaluation import SeedError, connect_claude, connect_copilot, write_json
from agentic_worker.main import (
    WorkerSettings,
    build_github_user,
    build_keys,
    run_runtimes,
)

Sessions = async_sessionmaker[AsyncSession]
ALEMBIC_INI = Path(__file__).resolve().parents[5] / "packages" / "api" / "alembic.ini"


def _figure(metric: Metric | None, *, percent: bool = False, unit: str = "") -> str:
    if metric is None or metric.value is None:
        return "n/a (n=0)" if metric is not None else "-"
    shown = f"{metric.value * 100:.0f}%" if percent else f"{metric.value:g}{unit}"
    return f"{shown} (n={metric.n})"


def format_report(report: ArchitectEvalReport) -> list[str]:
    """The report as the lines the CLI prints."""
    m = report.metrics
    head = f"{report.kind} report"
    if report.provider:
        head += f", {report.provider}" + (f" ({report.model})" if report.model else "")
    lines = [head]
    for case in report.cases:
        held = "ok  " if case.passed else "FAIL"
        failing = [k for k, v in case.expect.items() if not v]
        extra = f" [{', '.join(failing)}]" if failing else ""
        lines.append(
            f"  {held} {case.id}: {case.status}, {case.rounds} rounds"
            f"{', first time' if case.first_time_valid else ''}, "
            f"{case.based_on or 'no template'}{extra}"
        )
    lines += [
        f"first-time-valid:     {_figure(m.first_time_valid, percent=True)}",
        f"rounds to valid:      mean {_figure(m.rounds_to_valid.mean)}, "
        f"median {_figure(m.rounds_to_valid.median)}",
        "statuses:             "
        + ", ".join(f"{k} {_figure(v, percent=True)}" for k, v in m.status_shares.items() if v.n),
    ]
    if m.expectation_pass_rate is not None:
        lines += [
            f"expectations held:    {_figure(m.expectation_pass_rate, percent=True)}",
            f"template hit rate:    {_figure(m.template_hit_rate, percent=True)}",
        ]
    lines += [
        f"draft cost:           {_figure(m.draft_cost_usd, unit=' USD')}",
        f"draft time:           {_figure(m.draft_seconds, unit=' s')}",
    ]
    if m.edit_distance is not None:
        lines += [
            f"changes accepted:     {_figure(m.changes_accepted_share, percent=True)}",
            f"edit distance (ops):  {_figure(m.edit_distance.absolute)}, "
            f"ratio {_figure(m.edit_distance.ratio, percent=True)}, "
            f"run unedited {_figure(m.edit_distance.unedited, percent=True)}",
            f"run success rate:     {_figure(m.success_rate, percent=True)}",
            f"cost vs template:     {_figure(m.cost_vs_template, unit='x')}",
        ]
    return lines


def format_calibration(data: Calibration) -> list[str]:
    """The calibration data as the lines the CLI prints."""

    def floor(f: Floor) -> str:
        return (
            f"sample {f.sample} of {f.floor}: {'floor reached' if f.reached else 'below the floor'}"
        )

    est = data.estimate
    lines = [
        "9.6 estimate spreads (BASELINE_SPREAD, ALLOWANCE_SPREAD, ESTIMATE_TOKENS, ESTIMATE_MS):",
        f"  {floor(est.floor)}; by basis {est.by_basis or '{}'}",
        f"  cost:   inside {est.cost.inside}, below {est.cost.below}, above {est.cost.above}, "
        f"median actual/middle {est.cost.median_ratio} (n={est.cost.n}, target inside "
        f"{est.target_inside})",
        f"  active: inside {est.active_time.inside}, below {est.active_time.below}, "
        f"above {est.active_time.above}, median actual/middle {est.active_time.median_ratio} "
        f"(n={est.active_time.n})",
        "9.8 PLAN_FACTOR, MIN_PLAN_RUNS:",
        f"  {floor(data.plan.floor)}; runs by workflow {data.plan.workflows or '{}'}; "
        f"largest first plan over its mean {data.plan.max_over_mean}",
        "9.9 MIN_RUNS, MIN_COMPLETED, MIN_UPS:",
        f"  {floor(data.promotion.floor)}; versions with runs {data.promotion.versions}, "
        f"counted runs per version {data.promotion.runs_per_version}",
    ]
    return lines


@contextlib.asynccontextmanager
async def sessions_for(
    settings: WorkerSettings, *, temporary: bool = False
) -> AsyncGenerator[Sessions]:
    """Sessions on the worker's database, or on a throwaway Postgres (Testcontainers) migrated to
    head, for a replay in CI."""
    if not temporary:
        engine = create_async_engine(settings.database_url)
        try:
            yield async_sessionmaker(engine, expire_on_commit=False)
        finally:
            await engine.dispose()
        return
    from alembic import command
    from alembic.config import Config
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        config = Config(str(ALEMBIC_INI))
        config.set_main_option("sqlalchemy.url", url)
        await asyncio.to_thread(command.upgrade, config, "head")
        engine = create_async_engine(url)
        try:
            yield async_sessionmaker(engine, expire_on_commit=False)
        finally:
            await engine.dispose()


def _select(root: Path, pattern: str) -> list[ArchitectEvalCase]:
    cases = load_cases(root, pattern)
    if not cases:
        raise SystemExit(f"no case matches {pattern!r}")
    return cases


async def _replay(args: argparse.Namespace) -> int:
    root = args.root or find_root()
    cases = _select(root, args.cases)
    recordings = load_recordings(root)
    replayed = [c for c in cases if c.id in recordings]
    settings = WorkerSettings()
    async with sessions_for(settings, temporary=args.testcontainers) as sessions:
        workspace = await seed_eval_workspace(sessions, replayed, root)
        report = await run_replay(sessions, workspace, replayed, recordings)
    print("\n".join(format_report(report)))
    skipped = len(cases) - len(replayed)
    if skipped:
        print(f"{skipped} case(s) have no recording and were not replayed")
    if args.out:
        write_json(args.out, report)
    if not args.check:
        return 0
    baseline = load_baseline(root)
    if baseline is None:
        print("Architect eval: no baseline.json to compare with; nothing to check")
        return 0
    chosen = {c.id for c in cases}
    baseline = baseline.model_copy(update={"cases": [c for c in baseline.cases if c.id in chosen]})
    found = regressions(report, baseline)
    for line in found:
        print(f"Architect eval regression: {line}", file=sys.stderr)
    return 1 if found else 0


async def _live(args: argparse.Namespace) -> int:
    root = args.root or find_root()
    cases = _select(root, args.cases)
    settings = WorkerSettings()
    if settings.runtime != "claude":
        raise SystemExit("live runs a real provider: set AGENTIC_RUNTIME=claude")
    keys = build_keys(settings)
    if keys is None:
        raise SystemExit("set MASTER_KEY_FILE: the eval workspace stores the provider credential")
    github_user = build_github_user(settings)
    provider = cast(Provider, args.provider)
    try:
        async with sessions_for(settings) as sessions:
            workspace = await seed_eval_workspace(sessions, cases, root)
            connection = None
            try:
                if provider == "copilot":
                    source = (
                        (args.source_workspace, args.connection, github_user)
                        if args.connection
                        else None
                    )
                    connection = await connect_copilot(sessions, keys, workspace.id, source=source)
                else:
                    await connect_claude(sessions, keys, workspace.id)
            except SeedError as e:
                raise SystemExit(str(e)) from None
            print(f"eval workspace {workspace.id}: {len(cases)} cases on {provider}")
            open_runtime = run_runtimes(settings, sessions, keys, github_user=github_user)

            def progress(result: CaseResult) -> None:
                print(f"  {result.id}: {result.status}, {result.rounds} rounds", flush=True)

            report, recordings = await run_live(
                sessions,
                workspace,
                cases,
                open_runtime,
                provider=provider,
                model=args.model,
                connection=connection,
                progress=progress,
            )
    finally:
        if github_user is not None:
            await github_user.aclose()
    print("\n".join(format_report(report)))
    out: Path = args.out
    write_json(out / "report.json", report)
    write_recordings(out / "recordings", recordings)
    print(f"report and recordings written to {out}")
    if args.update_baseline:
        if len(cases) != len(load_cases(root)):
            print(
                "not updating the baseline: --cases selected a subset, and the baseline "
                "must hold the whole set",
                file=sys.stderr,
            )
            return 1
        write_json(root / "baseline.json", report)
        write_recordings(root / "recordings", recordings)
        print(f"baseline and recordings written to {root}")
    return 0


async def _stored(args: argparse.Namespace) -> ArchitectEvalReport:
    since = datetime.now(UTC) - timedelta(days=args.days) if args.days else None
    async with sessions_for(WorkerSettings()) as sessions, sessions() as session:
        return new_report(
            "stored",
            stored_metrics(
                await draft_records(session, args.workspace, since),
                await turn_decisions(session, args.workspace, since),
                await draft_run_outcomes(session, args.workspace, since),
            ),
        )


async def _report(args: argparse.Namespace) -> int:
    report = await _stored(args)
    print("\n".join(format_report(report)))
    if args.out:
        write_json(args.out, report)
    return 0


async def _calibrate(args: argparse.Namespace) -> int:
    async with sessions_for(WorkerSettings()) as sessions, sessions() as session:
        data = await calibration_data(session, args.workspace)
    print("\n".join(format_calibration(data)))
    if args.out:
        write_json(args.out, data)
    return 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agentic_worker.architect_eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--root", type=Path, help="the evaluation set, instead of evals/architect")
        p.add_argument("--cases", default="*", help="a glob of case ids; default all")

    live = sub.add_parser("live", help="draft every case on a real provider")
    common(live)
    live.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    live.add_argument("--model", help="a model, instead of the default")
    live.add_argument(
        "--connection", type=UUID, help="copy this personal connection of the dev stack"
    )
    live.add_argument("--source-workspace", type=UUID, help="the workspace of --connection")
    live.add_argument("--out", type=Path, default=Path("eval-out"), help="where to write")
    live.add_argument(
        "--update-baseline",
        action="store_true",
        help="also write baseline.json and the recordings into the set",
    )

    replay = sub.add_parser("replay", help="feed the recordings to today's code, no model")
    common(replay)
    replay.add_argument("--check", action="store_true", help="exit 1 on a regression")
    replay.add_argument("--out", type=Path, help="write the report as JSON")
    replay.add_argument(
        "--testcontainers", action="store_true", help="use a throwaway Postgres (Docker)"
    )

    for name, help_text in (
        ("report", "the metrics of a workspace's stored drafts and runs"),
        ("calibrate", "the data behind the placeholder constants"),
    ):
        stored = sub.add_parser(name, help=help_text)
        stored.add_argument("--workspace", type=UUID, required=True)
        stored.add_argument("--out", type=Path, help="write as JSON")
        if name == "report":
            stored.add_argument("--days", type=int, help="only drafts of the last N days")
    args = parser.parse_args(argv)
    if args.command == "live" and bool(args.connection) != bool(args.source_workspace):
        parser.error("--connection and --source-workspace go together")
    return args


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    run = {"live": _live, "replay": _replay, "report": _report, "calibrate": _calibrate}
    try:
        code = asyncio.run(run[args.command](args))
    except EvalSetError as e:
        raise SystemExit(f"Architect eval: {e}") from None
    sys.exit(code)

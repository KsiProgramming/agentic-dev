"""The golden evaluation on the command line (17.1).

    uv run python scripts/golden_eval.py fast
    uv run python scripts/golden_eval.py judge --case docs-sampleproject --run <run id>
    uv run python -m agentic_worker.golden_eval replay --check

`live` runs the golden cases on the stack's worker, so it runs inside its container
(`scripts/golden_eval.py` does that): it needs the stack's database and Redis, and agents on a
real provider (`AGENTIC_RUNTIME=claude`). Each run stays in a workspace of its own and can be read
in the console; it is cancelled once its outcome is read, so nothing is pushed. `replay` judges
the recorded outcomes again with today's checks, with no model and no database; `--check` exits 1
on a regression against each template's `baseline.json`. `judge` asks the rubric judge (17.2)
about runs already stored, to see how far it can be trusted.

A case that got worse than its baseline entry is written only with `--accept "<reason>"`, and
`replay --check --against <ref>` fails on a case worse than in the baseline at `ref` unless such
a reason was written for it (17.3).
"""

import argparse
import asyncio
import contextlib
import fnmatch
import logging
import os
import re
import signal
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import UUID

from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from agentic_engine.golden import (
    Accepted,
    CaseSet,
    GoldenCase,
    GoldenHistory,
    GoldenOutcome,
    GoldenReport,
    GoldenResult,
    HistoryCase,
    HistoryEntry,
    Recording,
    changed_entries,
    golden_case_hash,
    history_case,
    history_problems,
    is_worse,
    judge,
    new_report,
    regressions,
    short_reason,
)
from agentic_engine.golden.rubric import TOP_LEVEL, Rubric, Verdict
from agentic_engine.templates import get_template
from agentic_runtime import Provider
from agentic_secrets import install_redaction, redact_patterns, registered
from agentic_store import (
    DEFAULT_WORKSPACE_ID,
    delete_github_user_connection,
    get_run,
    get_run_summary,
    list_run_events,
)
from agentic_worker.evaluation import COPILOT_TOKEN_ENV, SeedError, git_commit, write_json
from agentic_worker.golden_eval.collect import run_models
from agentic_worker.golden_eval.loader import (
    BASELINE,
    HISTORY,
    GoldenSetError,
    find_root,
    load_baseline,
    load_baselines,
    load_cases,
    load_history,
    load_recordings,
    load_rubrics,
)
from agentic_worker.golden_eval.material import Material, RepoContents, gather, repo_contents
from agentic_worker.golden_eval.rubric_judge import JudgeContext, Judgement, judge_output
from agentic_worker.golden_eval.runner import recording_of, replay_case, run_case
from agentic_worker.golden_eval.seed import GoldenWorkspace, pick_source, seed_golden_workspace
from agentic_worker.golden_eval.sheet import scoring_sheet
from agentic_worker.golden_eval.spoil import KINDS, spoil, spread
from agentic_worker.main import (
    WorkerSettings,
    build_github_user,
    build_keys,
    run_runtimes,
    uses_github,
)

log = logging.getLogger(__name__)


def _duration(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}m{whole % 60:02d}s" if whole >= 60 else f"{whole}s"


def _cost(usd: float | None, places: int = 2) -> str:
    return "n/a" if usd is None else f"${usd:.{places}f}"


def _score(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _judge_score(result: GoldenResult) -> float | None:
    return result.verdict.score if result.verdict else None


def _details(result: GoldenResult) -> list[str]:
    """What is behind the trajectory's and the judge's scores, one line each."""
    lines: list[str] = []
    if result.trajectory:
        counts = result.trajectory.counts
        figures = {
            "waste": f"{counts.failed_calls} failed, {counts.repeated_calls} repeated calls",
            "steps": f"{counts.tool_calls} tool calls",
            "cost": _cost(result.usage.cost_usd),
            "time": _duration(result.seconds),
            "gates": f"{counts.send_backs} send-backs, {counts.unplanned_pauses} pauses",
        }
        parts = [
            f"{name} {value:.2f}" + (f" ({figures[name]})" if value < 1 else "")
            for name, value in result.trajectory.parts.items()
        ]
        lines.append(f"trajectory parts: {', '.join(parts)}")
        lines += [
            f"trajectory {name} not scored: {why}"
            for name, why in result.trajectory.left_out.items()
        ]
    verdict = result.verdict
    if verdict and verdict.not_judged:
        lines.append(f"not judged: {verdict.not_judged}")
    elif verdict:
        same = ", a vendor that also served the run" if verdict.same_vendor else ""
        lines.append(f"judged by {verdict.model}{same} ({_cost(verdict.usage.cost_usd, 3)})")
        lines += [
            f"{name} {level}/{TOP_LEVEL}: {verdict.reasons.get(name, '')}".rstrip(": ")
            for name, level in verdict.levels.items()
        ]
    return lines + [f"not checked: {what}" for what in result.unchecked]


def format_result(result: GoldenResult, web: str | None = None) -> list[str]:
    """A case as the lines the CLI prints: the line of its three scores, the items that did not
    hold, what is behind the scores and the run's page."""
    lines = [
        f"{result.status:<6} output {_score(result.score):<4} trajectory "
        f"{_score(result.trajectory.score if result.trajectory else None):<4} judge "
        f"{_score(_judge_score(result)):<4} {result.case:<28} "
        f"{_cost(result.usage.cost_usd):<6} {_duration(result.seconds)}"
    ]
    if result.error:
        lines.append(f"         could not be judged: {result.error}")
    lines += [f"         x {i.what}: {i.reason}" for i in result.items if not i.held]
    lines += [f"         {line}" for line in _details(result)]
    if result.run_id and web:
        lines.append(f"         {web.rstrip('/')}/runs/{result.run_id}")
    return lines


_WWW = re.compile(r"\b(www)\.", re.IGNORECASE)
_MARKUP = re.compile(r"([\\`*_{}\[\]<>()#!|~@])")


def _plain(text: str) -> str:
    """`text` with Markdown's marks escaped: a judge's reason comes from the output and the repo,
    so it must not become a link, an image or HTML in a summary."""
    escaped = _MARKUP.sub(r"\\\1", text).replace("://", ":\u200b//")
    return _WWW.sub("\\1\u200b.", escaped)


def summary_markdown(report: GoldenReport) -> str:
    rows = [
        f"| {r.case} | {r.status} | {_score(r.score)} "
        f"| {_score(r.trajectory.score if r.trajectory else None)} | {_score(_judge_score(r))} "
        f"| {_cost(r.usage.cost_usd)} | {_duration(r.seconds)} "
        f"| {_cost(r.verdict.usage.cost_usd if r.verdict else None, 3)} |"
        for r in report.results
    ]
    head = (
        f"### Golden cases ({report.set}): {report.passed} of {report.total} passed\n\n"
        "| Case | Result | Output | Trajectory | Judge | Cost | Time | Judge's cost |\n"
        "|---|---|---|---|---|---|---|---|\n"
    )
    text = head + "\n".join(rows) + "\n"
    for result in report.results:
        if details := _details(result):
            text += f"\n#### {result.case}\n\n" + "".join(f"- {_plain(d)}\n" for d in details)
    return text


def _select(root: Path, pattern: str, set_name: CaseSet) -> list[GoldenCase]:
    cases = load_cases(root, pattern, set_name)
    if not cases:
        raise SystemExit(f"no case of the {set_name} set matches {pattern!r}")
    return cases


def kept_from_another_provider(
    root: Path, template: str, recorded: set[str], provider: str | None
) -> list[str]:
    """The cases a recording of `recorded` would keep from a baseline made on another provider:
    a template's recording is of one provider."""
    baseline = load_baseline(root, template)
    if baseline is None or baseline.provider == provider:
        return []
    known = {c.id for c in load_cases(root)}
    return sorted(r.case for r in baseline.results if r.case in known and r.case not in recorded)


def write_baseline(
    out: Path,
    root: Path,
    cases: Sequence[GoldenCase],
    results: Sequence[GoldenResult],
    recordings: Sequence[Recording],
    *,
    commit: str | None,
    provider: str | None,
    model: str | None,
    dirty: bool = False,
    accept: str | None = None,
) -> tuple[list[str], list[str]]:
    """Write `<out>/<template>/recordings/<case>.json`, `baseline.json` and one more entry of
    `history.json` (17.4), laid out as `evals/`. A run that could not be judged replaces nothing,
    and a partial set keeps the other cases' entries. Returns the cases not judged, and those
    worse than their entry (17.3), which are written only with `accept`, the reason kept beside
    them."""
    everything = {c.id: c for c in load_cases(root)}
    held = {
        r.case
        for template in {c.template for c in cases}
        if (before := load_baseline(root, template))
        for r in before.results
        if r.verdict and r.verdict.levels
    }
    judged = {
        r.case: r
        for r in results
        if r.status != "error"
        # A judge that failed this time would drop the levels replay guards the case with.
        and not (r.case in held and not (r.verdict and r.verdict.levels))
    }
    # A case kept from a recording on another provider would be shown as this one's (17.4): such
    # a template is not recorded at all.
    for template in {c.template for c in cases}:
        recorded = {name for name in judged if everything[name].template == template}
        if kept_from_another_provider(root, template, recorded, provider):
            for name in recorded:
                del judged[name]
    left = sorted({c.id for c in cases} - set(judged))
    entries = {
        r.case: r
        for template in {c.template for c in cases}
        if (before := load_baseline(root, template))
        for r in before.results
    }
    worse: list[str] = []
    for name, result in list(judged.items()):
        before_entry = entries.get(name)
        if before_entry is None:
            continue
        accepted = before_entry.accepted
        if is_worse(before_entry, result):
            worse.append(name)
            if accept is None:
                del judged[name]
                continue
            accepted = Accepted(reason=accept, status=before_entry.status, score=before_entry.score)
        elif accepted and not is_worse(accepted, result):
            accepted = None  # it recovered
        judged[name] = result.model_copy(update={"accepted": accepted})
    for recording in recordings:
        if recording.case in judged:
            case = everything[recording.case]
            write_json(out / case.template / "recordings" / f"{case.id}.json", recording)
    for template in sorted({everything[c].template for c in judged}):
        before = load_baseline(root, template)
        merged = {r.case: r for r in before.results} if before else {}
        merged |= {
            name: r.model_copy(
                update={
                    "run_id": None,
                    "verdict": r.verdict.without_reasons() if r.verdict else None,
                }
            )
            for name, r in judged.items()
            if everything[name].template == template
        }
        kept = [merged[name] for name in sorted(merged) if name in everything]
        report = new_report(
            "live",
            kept,
            set_name="full",
            commit=commit,
            dirty=dirty,
            provider=provider,
            model=model,
        )
        write_json(out / template / BASELINE, report)
        history = load_history(root, template) or GoldenHistory(template=template)
        entry = _history_entry(
            root,
            history,
            report,
            everything,
            {r.case: r for r in recordings if r.case in judged},
        )
        write_json(
            out / template / HISTORY,
            history.model_copy(update={"entries": [*history.entries, entry]}),
        )
    return left, sorted(worse)


def _history_entry(
    root: Path,
    history: GoldenHistory,
    report: GoldenReport,
    cases: dict[str, GoldenCase],
    recorded: dict[str, Recording],
) -> HistoryEntry:
    """The history entry of a recording: every case of the new baseline. A case not recorded this
    time keeps what the entry before says of it, since the case may have changed since."""
    before = {c.case: c for c in history.entries[-1].cases} if history.entries else {}
    earlier = load_recordings(root, [cases[r.case] for r in report.results])
    found: list[HistoryCase] = []
    for result in report.results:
        recording = recorded.get(result.case)
        if recording is None and result.case in before:
            found.append(before[result.case])
            continue
        recording = recording or earlier.get(result.case)
        found.append(
            history_case(
                result,
                case_hash=golden_case_hash(cases[result.case]),
                workflow_hash=recording.workflow_hash if recording else None,
                recorded_at=recording.recorded_at if recording else report.generated_at,
            )
        )
    return HistoryEntry(
        recorded_at=report.generated_at,
        commit=report.commit,
        provider=report.provider,
        model=report.model,
        cases=found,
    )


async def judge_case(
    sessions: async_sessionmaker[AsyncSession],
    context: JudgeContext,
    rubrics: dict[str, Rubric],
    case: GoldenCase,
    outcome: GoldenOutcome,
    run_id: UUID,
    contents: RepoContents = repo_contents,
) -> Judgement:
    """The judge's verdict on one case's run. Never raises: a judge that fails does not lose the
    case's other scores."""
    rubric = rubrics.get(case.template)
    if rubric is None:
        why = f"evals/{case.template} has no rubric"
        return Judgement(Verdict(rubric="", not_judged=why))
    try:
        material = await gather(sessions, run_id, case, contents)
        return await judge_output(context, rubric, material, outcome.models)
    except Exception as e:
        log.exception("case %s could not be judged", case.id)
        return Judgement(
            Verdict(
                rubric=rubric.hash,
                not_judged=short_reason(redact_patterns(f"the judge failed: {e!r}")),
            )
        )


def write_transcript(out: Path, case: str, judgement: Judgement) -> None:
    path = out / "judge" / f"{case}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(judgement.transcript() + "\n", encoding="utf-8", newline="\n")


async def _live(args: argparse.Namespace) -> int:
    root: Path = args.root or find_root()
    set_name: CaseSet = args.set
    cases = _select(root, args.cases, set_name)
    rubrics = load_rubrics(root)
    settings = WorkerSettings()
    if settings.runtime != "claude":
        raise SystemExit(
            "a golden run needs agents on a real provider: set AGENTIC_RUNTIME=claude on the "
            "stack's worker (.env) and restart it"
        )
    keys = build_keys(settings)
    if keys is None:
        raise SystemExit("set MASTER_KEY_FILE: the golden workspace stores the provider credential")
    provider = cast(Provider, args.provider)
    if args.update_baseline:
        # Asked before any run, which costs money.
        chosen = {c.id for c in cases}
        for template in sorted({c.template for c in cases}):
            if others := kept_from_another_provider(root, template, chosen, provider):
                raise SystemExit(
                    f"{template} was recorded on another provider: run all of its cases to "
                    f"record it on {provider} (left out: {', '.join(others)})"
                )
    judge_provider = None if args.no_judge else cast(Provider, args.judge_provider or provider)
    commit = args.commit or git_commit()
    model = settings.copilot_model if provider == "copilot" else settings.claude_model
    needs_github: list[str] = []
    for case in cases:
        template = get_template(case.template)
        assert template is not None
        if uses_github(template.build_spec(case.parameters)):
            needs_github.append(case.id)
    engine = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    redis = Redis.from_url(settings.redis_url)  # pyright: ignore[reportUnknownMemberType]
    github_user = build_github_user(settings) if judge_provider else None
    open_runtime = run_runtimes(settings, sessions, keys, github_user=github_user)
    out: Path = args.out
    results: list[GoldenResult] = []
    recordings: list[Recording] = []
    workspace: GoldenWorkspace | None = None
    try:
        try:
            workspace = await seed_golden_workspace(
                sessions,
                keys,
                settings,
                provider=provider,
                source_workspace=args.source_workspace or DEFAULT_WORKSPACE_ID,
                connection=args.connection,
                token_in_env=bool(os.environ.get(COPILOT_TOKEN_ENV)),
                needs_github=needs_github,
                judge_provider=judge_provider,
            )
        except SeedError as e:
            raise SystemExit(str(e)) from None
        print(
            f"golden workspace {workspace.id}: {len(cases)} cases on {provider} ({model})",
            flush=True,
        )
        for case in cases:
            print(f"running  {case.id} ...", flush=True)
            started: list[UUID] = []
            try:
                outcome, run_id = await run_case(
                    sessions, redis, workspace, case, started=started.append
                )
            except Exception as e:  # one case that breaks does not end the set
                log.exception("case %s could not be run", case.id)
                outcome = GoldenOutcome(error=short_reason(f"the runner failed: {e!r}"))
                run_id = started[0] if started else None
            # The run is cancelled by now, so the judge costs it nothing and holds nothing.
            verdict = None
            if judge_provider and run_id and outcome.error is None:
                context = JudgeContext(
                    workspace.id,
                    open_runtime,
                    judge_provider,
                    workspace.copilot_connection if judge_provider == "copilot" else None,
                )
                judgement = await judge_case(sessions, context, rubrics, case, outcome, run_id)
                verdict = judgement.verdict
                write_transcript(out, case.id, judgement)
            result = judge(case, outcome, str(run_id) if run_id else None, verdict)
            results.append(result)
            recordings.append(
                recording_of(
                    case,
                    outcome,
                    commit=commit,
                    provider=provider,
                    model=model,
                    at=datetime.now(UTC),
                    verdict=verdict,
                )
            )
            print("\n".join(format_result(result, settings.web_base_url)), flush=True)
    finally:
        # The copy of the person's token is for this evaluation only.
        if workspace is not None and workspace.copilot_connection is not None:
            await delete_github_user_connection(
                sessions, workspace.id, workspace.copilot_connection[0]
            )
        if github_user is not None:
            await github_user.aclose()
        await redis.aclose()
        await engine.dispose()
    report = new_report(
        "live",
        results,
        set_name=set_name,
        commit=commit,
        dirty=args.dirty,
        provider=provider,
        model=model,
    )
    write_json(out / "report.json", report)
    (out / "summary.md").write_text(summary_markdown(report), encoding="utf-8", newline="\n")
    print(
        f"{report.passed} of {report.total} passed, cost {_cost(report.cost_usd)}, "
        f"judge's cost {_cost(report.judge_cost_usd, 3)}"
    )
    if args.update_baseline:
        left, worse = write_baseline(
            out / "evals",
            root,
            cases,
            results,
            recordings,
            commit=commit,
            provider=provider,
            model=model,
            dirty=args.dirty,
            accept=args.accept,
        )
        if left:
            print(
                "not recorded, as the run or the judge did not judge them, or their template "
                f"would then hold two providers: {', '.join(left)}",
                file=sys.stderr,
            )
        if worse and args.accept:
            print(f"recorded as accepted drops: {', '.join(worse)}", file=sys.stderr)
        elif worse:
            print(
                f"not recorded, as they are worse than in the baseline: {', '.join(worse)}. Read "
                'their runs, then run them again with --accept "<reason>" if it is meant',
                file=sys.stderr,
            )
            return 1
    return 0 if report.passed == report.total else 1


async def stored_material(
    sessions: async_sessionmaker[AsyncSession], case: GoldenCase, run_id: UUID
) -> Material:
    """What the judge reads of a stored run, which must be a run of `case`."""
    stored = await get_run(sessions, run_id)
    summary = await get_run_summary(sessions, run_id)
    if stored is None or summary is None:
        raise SystemExit(f"no run {run_id}")
    ran = (summary.template_id, stored.base_sha, summary.template_parameters or {}, stored.input)
    if ran != (case.template, case.sha, case.parameters, case.input):
        raise SystemExit(f"run {run_id} is not a run of the case {case.id}")
    material = await gather(sessions, run_id, case)
    if isinstance(material, str):
        raise SystemExit(f"run {run_id} cannot be judged: {material}")
    return material


def levels_line(verdict: Verdict) -> str:
    if verdict.not_judged:
        return f"not judged: {verdict.not_judged}"
    levels = " ".join(f"{name}={level}" for name, level in verdict.levels.items())
    return f"{_score(verdict.score)} {levels} ({verdict.model}, {_cost(verdict.usage.cost_usd, 3)})"


async def judge_again(
    sessions: async_sessionmaker[AsyncSession],
    context: JudgeContext,
    rubrics: dict[str, Rubric],
    entries: Sequence[tuple[GoldenCase, UUID]],
    *,
    repeat: int,
    spoiled: list[str],
    out: Path,
) -> int:
    """Judge stored runs `repeat` times each, with their output damaged by `spoiled`, and print
    the levels and how far apart they are."""
    code = 0
    for case, run_id in entries:
        rubric = rubrics.get(case.template)
        if rubric is None:
            raise SystemExit(f"evals/{case.template} has no rubric")
        material = await stored_material(sessions, case, run_id)
        try:
            material = spoil(material, spoiled)
        except ValueError as e:
            raise SystemExit(str(e)) from None
        models = run_models(await list_run_events(sessions, run_id))
        name = "-".join([case.id, *spoiled])
        print(f"{name} (run {run_id}), rubric {rubric.hash}", flush=True)
        verdicts: list[Verdict] = []
        for number in range(1, repeat + 1):
            judgement = await judge_output(context, rubric, material, models)
            verdicts.append(judgement.verdict)
            write_transcript(out, name if repeat == 1 else f"{name}-{number}", judgement)
            print(f"  {number}: {levels_line(judgement.verdict)}", flush=True)
            for criterion, reason in judgement.verdict.reasons.items():
                print(f"       {criterion}: {reason}", flush=True)
        if any(v.not_judged for v in verdicts):
            code = 1
        if repeat > 1:
            apart = ", ".join(f"{n} {d}" for n, d in spread(verdicts).items())
            print(f"  spread (highest less lowest level): {apart}", flush=True)
    return code


async def _judge(args: argparse.Namespace) -> int:
    root: Path = args.root or find_root()
    if len(args.case) != len(args.run):
        raise SystemExit("give one --run for each --case")
    known = {c.id: c for c in load_cases(root)}
    if unknown := [c for c in args.case if c not in known]:
        raise SystemExit(f"no such case: {', '.join(unknown)}")
    entries = [(known[c], run) for c, run in zip(args.case, args.run, strict=True)]
    rubrics = load_rubrics(root)
    settings = WorkerSettings()
    engine = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    github_user = None
    try:
        if args.sheet:
            sheet = [
                (case, rubrics[case.template], await stored_material(sessions, case, run))
                for case, run in entries
            ]
            args.out.mkdir(parents=True, exist_ok=True)
            path = args.out / "sheet.md"
            path.write_text(scoring_sheet(sheet), encoding="utf-8", newline="\n")
            print(f"scoring sheet: {path}")
            return 0
        if settings.runtime != "claude":
            raise SystemExit("judging needs a real provider: set AGENTIC_RUNTIME=claude")
        provider = cast(Provider, args.provider)
        workspace = args.source_workspace or DEFAULT_WORKSPACE_ID
        # Nothing is stored and no run is created, so the person's own connection is used as
        # it is: there is nothing to copy or to clean up.
        github_user = build_github_user(settings)
        connection = None
        if provider == "copilot":
            try:
                chosen = args.connection or await pick_source(sessions, workspace)
            except SeedError as e:
                raise SystemExit(str(e)) from None
            connection = (chosen, "golden judge")
        open_runtime = run_runtimes(
            settings, sessions, build_keys(settings), github_user=github_user
        )
        context = JudgeContext(workspace, open_runtime, provider, connection)
        return await judge_again(
            sessions,
            context,
            rubrics,
            entries,
            repeat=args.repeat,
            spoiled=args.spoil,
            out=args.out,
        )
    finally:
        if github_user is not None:
            await github_user.aclose()
        await engine.dispose()


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, encoding="utf-8", check=False
    )
    if done.returncode != 0:
        raise SystemExit(f"Golden eval: git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def baselines_at(root: Path, ref: str, templates: Sequence[str]) -> dict[str, GoldenReport]:
    """The baseline of each template as it is at `ref`; a template with none there is left out."""
    _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    found: dict[str, GoldenReport] = {}
    for template in templates:
        path = f"{template}/{BASELINE}"
        if not _git(root, "ls-tree", "--name-only", ref, "--", path).strip():
            continue
        text = _git(root, "show", f"{ref}:./{path}")
        try:
            found[template] = GoldenReport.model_validate_json(text)
        except ValueError as e:
            raise SystemExit(f"Golden eval: {path} at {ref} cannot be read: {e}") from None
    return found


def history_at(root: Path, ref: str, template: str) -> GoldenHistory | None:
    """The template's history as it is at `ref`, or `None` when it has none there."""
    path = f"{template}/{HISTORY}"
    if not _git(root, "ls-tree", "--name-only", ref, "--", path).strip():
        return None
    try:
        return GoldenHistory.model_validate_json(_git(root, "show", f"{ref}:./{path}"))
    except ValueError as e:
        raise SystemExit(f"Golden eval: {path} at {ref} cannot be read: {e}") from None


def history_found(root: Path, baselines: dict[str, GoldenReport], against: str | None) -> list[str]:
    """What is wrong with the history of each template that has a baseline (17.4): its last entry
    agrees with the baseline, and with `against` no entry of that ref is gone or changed."""
    lines: list[str] = []
    for template, baseline in sorted(baselines.items()):
        history = load_history(root, template)
        if history is None:
            lines.append(f"{template}: has no history.json")
            continue
        lines += history_problems(history, baseline)
        earlier = history_at(root, against, template) if against else None
        if earlier and changed_entries(earlier.entries, history.entries):
            lines.append(
                f"{template}: an entry of history.json that is in {against} was changed or "
                "removed; history is only added to"
            )
    return lines


def worse_than(
    report: GoldenReport,
    accepted_in: dict[str, GoldenReport],
    earlier: dict[str, GoldenReport],
    ref: str,
) -> list[str]:
    """One line per case worse in `report` than in `earlier` (the baselines at `ref`), unless the
    baseline here accepts it: with a reason `ref` does not have yet, and no worse than written."""
    now = {r.case: r for r in report.results}
    lines: list[str] = []
    for template, baseline in earlier.items():
        here = accepted_in.get(template)
        entries = {r.case: r for r in here.results} if here else {}
        for before in baseline.results:
            after = now.get(before.case)
            if after is None or not is_worse(before, after):
                continue
            entry = entries.get(before.case)
            if (
                entry
                and entry.accepted
                and entry.accepted != before.accepted
                and not is_worse(entry, after)
            ):
                continue
            lines.append(
                f"{before.case}: worse than in {ref} ({before.status} {_score(before.score)}, "
                f"now {after.status} {_score(after.score)}); if it is meant, record it with "
                '--update-baseline --accept "<reason>"'
            )
    return lines


def replay(root: Path, pattern: str, against: str | None = None) -> tuple[GoldenReport, list[str]]:
    """Judge the recordings again, and say what regressed against the baselines here and, with
    `against`, against those of that git ref."""
    cases = _select(root, pattern, "full")
    recordings = load_recordings(root, cases)
    rubrics = load_rubrics(root)
    results = [
        replay_case(c, recordings[c.id], rubrics.get(c.template))
        for c in cases
        if c.id in recordings
    ]
    report = new_report("replay", results, set_name="full", commit=git_commit())
    found: list[str] = []
    baselines = load_baselines(root)
    for baseline in baselines.values():
        chosen = [r for r in baseline.results if fnmatch.fnmatchcase(r.case, pattern)]
        found += regressions(report, baseline.model_copy(update={"results": chosen}))
    # Only a stale recording cannot be judged again, whatever its case did in the baseline.
    named = {line.split(":")[0] for line in found}
    found += [f"{r.case}: {r.error}" for r in results if r.error and r.case not in named]
    # A case nothing was recorded for would otherwise never be checked.
    named = {line.split(":")[0] for line in found}
    for case in cases:
        entries = baselines[case.template].results if case.template in baselines else []
        if case.id in named:
            continue
        if case.id not in recordings:
            found.append(f"{case.id}: has no recording")
        elif case.id not in {r.case for r in entries}:
            found.append(f"{case.id}: is not in its template's baseline")
    if against:
        templates = sorted({c.template for c in cases})
        earlier = baselines_at(root, against, templates)
        found += worse_than(report, baselines, earlier, against)
    found += history_found(root, baselines, against)
    return report, found


async def _replay(args: argparse.Namespace) -> int:
    root: Path = args.root or find_root()
    report, found = replay(root, args.cases, args.against)
    for result in report.results:
        print("\n".join(format_result(result)))
    print(f"{report.passed} of {report.total} recorded cases passed")
    if args.out:
        write_json(args.out, report)
    if not args.check:
        return 0
    for line in found:
        print(f"Golden eval regression: {line}", file=sys.stderr)
    return 1 if found else 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agentic_worker.golden_eval",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--root", type=Path, help="the golden set, instead of evals/")
        p.add_argument("--cases", default="*", help="a glob of case ids; default all")

    live = sub.add_parser("live", help="run the cases on a real provider")
    common(live)
    live.add_argument("--set", choices=["fast", "full"], default="fast")
    live.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    live.add_argument("--connection", type=UUID, help="the personal Copilot connection to use")
    live.add_argument(
        "--source-workspace",
        type=UUID,
        help="the workspace whose Copilot and GitHub connections are used; default Default",
    )
    live.add_argument("--out", type=Path, default=Path("golden-out"), help="where to write")
    live.add_argument("--no-judge", action="store_true", help="do not ask the judge")
    live.add_argument(
        "--judge-provider", choices=["copilot", "claude"], help="default: the runs' provider"
    )
    live.add_argument("--update-baseline", action="store_true")
    live.add_argument("--accept", help="why a worse case is written to the baseline anyway")
    live.add_argument("--commit", help="the commit being evaluated, where there is no checkout")
    live.add_argument("--dirty", action="store_true", help="the tree has uncommitted changes")
    live.add_argument("--pid-file", type=Path, help="write the process id here, to interrupt it")

    one = sub.add_parser("judge", help="ask the judge again about stored runs, to test it")
    one.add_argument("--root", type=Path, help="the golden set, instead of evals/")
    one.add_argument("--case", action="append", required=True, help="a case id; repeatable")
    one.add_argument(
        "--run", type=UUID, action="append", required=True, help="its stored run; repeatable"
    )
    one.add_argument("--repeat", type=int, default=1, help="judge each this many times")
    one.add_argument(
        "--spoil",
        action="append",
        default=[],
        choices=KINDS,
        help="damage the output first; repeatable, flattery after another",
    )
    one.add_argument("--sheet", action="store_true", help="write a scoring sheet, ask no model")
    one.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    one.add_argument("--connection", type=UUID, help="the personal Copilot connection to use")
    one.add_argument("--source-workspace", type=UUID, help="default: the Default workspace")
    one.add_argument("--out", type=Path, default=Path("golden-out"), help="where to write")

    again = sub.add_parser("replay", help="judge the recordings again, no model")
    common(again)
    again.add_argument("--check", action="store_true", help="exit 1 on a regression")
    again.add_argument("--against", help="a git ref whose baselines no case may be worse than")
    again.add_argument("--out", type=Path, help="write the report as JSON")
    args = parser.parse_args(argv)
    if args.command == "live" and args.no_judge and args.update_baseline:
        # A baseline with no levels would no longer hold the judge's score.
        parser.error("--update-baseline needs the judge: drop --no-judge")
    if args.command == "live" and args.accept is not None:
        args.accept = args.accept.strip()
        if not args.accept or not args.update_baseline:
            parser.error("--accept takes a reason and goes with --update-baseline")
    return args


async def _interruptible(args: argparse.Namespace) -> int:
    """`live`, with SIGTERM as an interrupt too: the current run is cancelled either way."""
    task = asyncio.current_task()
    assert task is not None
    with contextlib.suppress(NotImplementedError):  # Windows event loops
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    return await _live(args)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    # Redaction sits on the root logger's handlers, so there has to be one.
    logging.basicConfig(level=logging.WARNING)
    install_redaction()
    if args.command == "live" and args.pid_file:
        args.pid_file.write_text(str(os.getpid()), encoding="utf-8")
    token = os.environ.get(COPILOT_TOKEN_ENV, "").strip()
    commands = {"live": _interruptible, "judge": _judge, "replay": _replay}
    try:
        with registered(SecretStr(token)):
            code = asyncio.run(commands[args.command](args))
    except GoldenSetError as e:
        raise SystemExit(f"Golden eval: {e}") from None
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("interrupted: the current run was cancelled", file=sys.stderr)
        sys.exit(130)
    sys.exit(code)

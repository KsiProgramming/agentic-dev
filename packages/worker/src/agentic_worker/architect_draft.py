"""The Architect on the command line (9.3): `propose_ops` for one goal, with the transcript to read
call by call. A development tool, not a product surface (9.4 adds the endpoint).

It opens the provider runtime as the worker does (for Copilot, the personal connection of a
person), writes every `AgentEvent` as one line of a JSONL file, and prints per round its op count,
whether it was valid and its issue codes, then the status, tokens, cost and time. It stores nothing
and writes no `run_events` row and no audit entry. The files hold tool answers and repo content, so
keep them out of the repo.

    uv run python -m agentic_worker.architect_draft --workspace <id> --repo <owner/name> \\
        --provider copilot --name "Docs" --goal "..." --out draft.jsonl --draft-out draft.json
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from agentic_runtime import AgentEvent, agent_event_adapter
from agentic_store import WorkflowNotFoundError, list_github_user_connections
from agentic_tools.architect import DraftBase
from agentic_worker.architect import ArchitectDraft, GoalFile, propose_ops
from agentic_worker.main import (
    WorkerSettings,
    build_github_user,
    build_keys,
    run_runtimes,
)


def rationale_lines(draft: ArchitectDraft) -> list[str]:
    """Each node of the draft's spec that has a `rationale`, in document order: its id, kind and
    reason, so the CLI and the draft page (9.4) read the same."""
    found: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            node = cast(dict[str, object], value)
            reason = node.get("rationale")
            if isinstance(node.get("type"), str) and isinstance(reason, str) and reason:
                found.append(f"  {node.get('id')} ({node['type']}): {reason}")
            for child in node.values():
                walk(child)
        elif isinstance(value, list):
            for child in cast(list[object], value):
                walk(child)

    if draft.spec is not None:
        walk(draft.spec.get("root"))
    return found


def estimate_lines(draft: ArchitectDraft) -> list[str]:
    """What the draft is based on and the platform estimate of it (9.6), as the page shows it."""
    based = draft.based_on.get("template_id") if draft.based_on else None
    workflow = draft.based_on.get("workflow") if draft.based_on else None
    if isinstance(workflow, dict):
        # A workspace template (9.9): say which stored version it is.
        based = f"{based} (version {workflow.get('version')})"
    out = [f"based on: {based}" if based else "based on: built from primitives"]
    estimate = draft.estimate
    if estimate is None:
        return (
            [*out, f"estimate: unavailable ({draft.estimate_error})"]
            if draft.estimate_error
            else out
        )
    agents, cost, active = estimate["agents"], estimate["cost_usd"], estimate["active_ms"]
    assert isinstance(agents, dict) and isinstance(cost, dict) and isinstance(active, dict)
    unpriced = estimate.get("unpriced_nodes")
    least = "at least " if unpriced else ""
    out.append(
        f"estimate: {agents['min']}-{agents['max']} agents, {least}${cost['low']:.2f}-"
        f"${cost['high']:.2f} per run, {_seconds(active['low'])}-{_seconds(active['high'])} active"
        f" (basis: {estimate['basis']}, {estimate['runs_used']} past runs)"
    )
    return out


def _seconds(ms: object) -> str:
    return f"{int(ms) / 1000:.0f}s" if isinstance(ms, int | float) else "?"


def summary_lines(draft: ArchitectDraft) -> list[str]:
    out = [
        f"round {r.round}: {r.op_count} ops, {'valid' if r.valid else 'not valid'}"
        + (f", issues: {', '.join(r.issue_codes)}" if r.issue_codes else "")
        + (f", op error: {r.op_error_code}" if r.op_error_code else "")
        for r in draft.rounds
    ]
    if reasons := rationale_lines(draft):
        out += ["why each node is there:", *reasons]
    out += estimate_lines(draft)
    usage = draft.usage
    out.append(f"status: {draft.status}" + (f" ({draft.failure})" if draft.failure else ""))
    out.append(f"tokens: {usage.input_tokens} in, {usage.output_tokens} out")
    out.append(f"cost: ${usage.cost_usd:.4f}; models: {', '.join(usage.models) or 'unknown'}")
    out.append(f"time: {draft.seconds:.1f}s")
    return out


async def pick_connection(
    sessions: async_sessionmaker[AsyncSession], workspace_id: UUID, wanted: UUID | None
) -> tuple[UUID, str]:
    """The person whose Copilot is used: the connection `wanted`, else the workspace's only usable
    one. Raises `SystemExit` with a fixed text when there is none or several."""
    people = await list_github_user_connections(sessions, workspace_id)
    usable = [p for p in people if p.needs_attention is None]
    if wanted is not None:
        usable = [p for p in usable if p.id == wanted]
    if len(usable) != 1:
        raise SystemExit(
            "the Architect needs one personal GitHub connection of the workspace for Copilot: "
            "pass --connection <id> to choose between several, or connect one in Settings"
        )
    return usable[0].id, usable[0].login


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agentic_worker.architect_draft", description=__doc__)
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--repo", required=True, help="owner/name of a profiled repo")
    parser.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    parser.add_argument("--connection", type=UUID, help="the personal connection, for Copilot")
    parser.add_argument("--model", help="a model, instead of the default")
    parser.add_argument("--out", type=Path, required=True, help="the JSONL transcript to write")
    parser.add_argument("--draft-out", type=Path, help="the ArchitectDraft to write, as JSON")
    goal = parser.add_mutually_exclusive_group()
    goal.add_argument("--goal")
    goal.add_argument("--goal-file", type=Path, help="a text file holding the goal")
    parser.add_argument(
        "--goal-file-md",
        type=Path,
        help="a Markdown file that is the goal (9.11), sent as an upload goal file; "
        "--goal or --goal-file may add a line saying what to do with it",
    )
    base = parser.add_mutually_exclusive_group(required=True)
    base.add_argument("--name", help="a new workflow of this name, from a blank spec")
    base.add_argument("--workflow", help="an existing workflow to edit")
    parser.add_argument("--base-version", type=int, help="with --workflow: its version")
    args = parser.parse_args(argv)
    if args.base_version is not None and args.workflow is None:
        parser.error("--base-version goes with --workflow")
    if args.goal is None and args.goal_file is None and args.goal_file_md is None:
        parser.error("give --goal, --goal-file or --goal-file-md")
    return args


MAX_GOAL_FILE_BYTES = 64 * 1024
"""The most of a goal file a draft takes, as the API's (9.11)."""


def read_goal_file(path: Path) -> GoalFile:
    """The Markdown file at `path` as an upload goal file. Raises `SystemExit` with a fixed text
    when it is not Markdown, not UTF-8, empty or over 64 KB, as the API refuses it."""
    if path.suffix.lower() not in (".md", ".markdown"):
        raise SystemExit(f"{path.name} is not a Markdown file (.md)")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise SystemExit(f"{path.name} is not UTF-8 text") from None
    if not text.strip():
        raise SystemExit(f"{path.name} is empty")
    if len(text.encode()) > MAX_GOAL_FILE_BYTES:
        raise SystemExit(f"{path.name} is over {MAX_GOAL_FILE_BYTES // 1024} KB")
    return GoalFile(name=path.name, source="upload", text=text)


async def _main(args: argparse.Namespace) -> int:
    settings = WorkerSettings()
    goal = (
        args.goal
        if args.goal is not None
        else args.goal_file.read_text(encoding="utf-8")
        if args.goal_file is not None
        else ""
    )
    goal_file = read_goal_file(args.goal_file_md) if args.goal_file_md is not None else None
    base = DraftBase(name=args.name, workflow_id=args.workflow, base_version=args.base_version)
    db = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(db, expire_on_commit=False)
    github_user = build_github_user(settings)
    try:
        connection = (
            await pick_connection(sessions, args.workspace, args.connection)
            if args.provider == "copilot"
            else None
        )
        open_runtime = run_runtimes(
            settings, sessions, build_keys(settings), github_user=github_user
        )
        with args.out.open("w", encoding="utf-8", newline="\n") as file:

            def write(event: AgentEvent) -> None:
                file.write(agent_event_adapter.dump_json(event).decode() + "\n")
                file.flush()

            draft = await propose_ops(
                sessions,
                args.workspace,
                open_runtime,
                repo=args.repo,
                goal=goal.strip(),
                base=base,
                provider=args.provider,
                model=args.model,
                connection=connection,
                on_event=write,
                goal_file=goal_file,
            )
    except WorkflowNotFoundError:
        raise SystemExit(
            f"no workflow {args.workflow!r} (or that version) in this workspace"
        ) from None
    finally:
        if github_user is not None:
            await github_user.aclose()
        await db.dispose()
    if args.draft_out is not None:
        args.draft_out.write_text(draft.model_dump_json(indent=2), encoding="utf-8", newline="\n")
    print("\n".join(summary_lines(draft)))
    print(f"transcript: {args.out}")
    return 0 if draft.status == "valid" else 1


def main() -> None:
    sys.exit(asyncio.run(_main(parse_args())))


if __name__ == "__main__":
    main()


__all__ = ["parse_args", "pick_connection", "summary_lines"]

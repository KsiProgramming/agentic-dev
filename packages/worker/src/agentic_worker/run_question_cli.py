"""Asking a run why, on the command line (14.4): `answer_question` for one stored run, with the
transcript to read call by call. A development tool for the spike and the real run, not a product
surface (the console asks through the API and a worker job).

It opens the provider runtime as the worker does (for Copilot, the personal connection of a
person), writes every `AgentEvent` and the `RunAnswer` as lines of a JSONL file, and prints the
answer, its links, tokens, cost and time. It stores nothing and writes no `run_events` row and no
audit entry. The files hold run content, so keep them out of the repo.

    uv run python -m agentic_worker.run_question_cli --workspace <id> --run <id> \\
        --provider copilot --question "Why did the writer change a.py?" --out question.jsonl
"""

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agentic_runtime import AgentEvent, agent_event_adapter
from agentic_worker.architect_draft import pick_connection
from agentic_worker.main import WorkerSettings, build_github_user, build_keys, run_runtimes
from agentic_worker.run_question import Anchor, RunAnswer, answer_question


def parse_anchor(text: str) -> Anchor:
    """`path:start-end` (or `path:line`) as an `Anchor`."""
    path, _, lines = text.rpartition(":")
    start, _, end = lines.partition("-")
    try:
        return Anchor(path, int(start), int(end or start))
    except ValueError:
        raise SystemExit("--anchor is path:start-end, e.g. src/app.py:4-9") from None


def summary_lines(answer: RunAnswer) -> list[str]:
    out = [f"status: {answer.status}" + (f" ({answer.failure})" if answer.failure else "")]
    if answer.text:
        out += ["", answer.text, ""]
    out.append(
        "turns cited: " + (", ".join(f"{c.seq} ({c.step})" for c in answer.citations) or "-")
    )
    out.append(
        "turns read: " + (", ".join(f"{c.seq} ({c.step})" for c in answer.turns_read) or "-")
    )
    out.append(f"citations dropped: {answer.dropped_citations}; tool calls: {answer.tool_calls}")
    usage = answer.usage
    out.append(f"tokens: {usage.input_tokens} in, {usage.output_tokens} out")
    out.append(f"cost: ${usage.cost_usd:.4f}; models: {', '.join(usage.models) or 'unknown'}")
    out.append(f"time: {answer.seconds:.1f}s")
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agentic_worker.run_question_cli", description=__doc__)
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--run", type=UUID, required=True)
    parser.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    parser.add_argument("--connection", type=UUID, help="the personal connection, for Copilot")
    parser.add_argument("--model", help="a model, instead of the default")
    parser.add_argument("--question", required=True)
    parser.add_argument("--anchor", help="path:start-end, lines the question is about")
    parser.add_argument("--out", type=Path, required=True, help="the JSONL transcript to write")
    return parser.parse_args(argv)


async def _main(args: argparse.Namespace) -> int:
    settings = WorkerSettings()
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

            try:
                answer = await answer_question(
                    sessions,
                    args.workspace,
                    open_runtime,
                    run_id=args.run,
                    question=args.question,
                    anchor=parse_anchor(args.anchor) if args.anchor else None,
                    provider=args.provider,
                    model=args.model,
                    connection=connection,
                    on_event=write,
                )
            except LookupError:
                raise SystemExit("no such run in this workspace") from None
            file.write(answer.model_dump_json() + "\n")
    finally:
        if github_user is not None:
            await github_user.aclose()
        await db.dispose()
    print("\n".join(summary_lines(answer)))
    print(f"transcript: {args.out}")
    return 0 if answer.status == "answered" else 1


def main() -> None:
    sys.exit(asyncio.run(_main(parse_args())))


if __name__ == "__main__":
    main()

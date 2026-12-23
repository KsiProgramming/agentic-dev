"""Drafting a definition from a file on the command line (15.5): `draft_definition` on one file,
with the transcript to read call by call. A development tool for the try-out, not a product
surface (the forms ask through the API and a worker job).

It opens the provider runtime as the worker does (for Copilot, the personal connection of a
person), writes every `AgentEvent` and the outcome as lines of a JSONL file, and prints the
status, rounds, result, tokens, cost and time. It stores nothing. The file is redacted as the API
redacts it. The output holds file content, so keep it out of the repo.

    uv run python -m agentic_worker.definition_draft_cli --workspace <id> --kind tool \\
        --file evals/definitions/files/team-service.md --out draft.jsonl
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agentic_runtime import AgentEvent, agent_event_adapter
from agentic_secrets import redact_patterns_counted
from agentic_worker.architect_draft import pick_connection
from agentic_worker.definition_draft import DefinitionOutcome, DefinitionTask, draft_definition
from agentic_worker.main import WorkerSettings, build_github_user, build_keys, run_runtimes


def summary_lines(outcome: DefinitionOutcome) -> list[str]:
    out = [f"status: {outcome.status}" + (f" ({outcome.failure})" if outcome.failure else "")]
    out += [
        f"round {r['round']}: {'valid' if r['valid'] else r['problem_codes']}"
        for r in outcome.rounds
    ]
    out.append(json.dumps(outcome.result, indent=2, ensure_ascii=False))
    usage = outcome.usage
    out.append(f"tokens: {usage.input_tokens} in, {usage.output_tokens} out")
    out.append(f"cost: ${usage.cost_usd:.4f}; models: {', '.join(usage.models) or 'unknown'}")
    out.append(f"tool calls: {outcome.tool_calls}; time: {outcome.seconds:.1f}s")
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="agentic_worker.definition_draft_cli")
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--kind", choices=["tool", "skill", "template"], required=True)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--note", default="")
    parser.add_argument("--spec", type=Path, help="the workflow spec (JSON), for a template")
    parser.add_argument("--provider", choices=["copilot", "claude"], default="copilot")
    parser.add_argument("--connection", type=UUID, help="the personal connection, for Copilot")
    parser.add_argument("--model", help="a model, instead of the default")
    parser.add_argument("--out", type=Path, required=True, help="the JSONL transcript to write")
    return parser.parse_args(argv)


async def _main(args: argparse.Namespace) -> int:
    settings = WorkerSettings()
    db = create_async_engine(settings.database_url)
    sessions = async_sessionmaker(db, expire_on_commit=False)
    github_user = build_github_user(settings)
    text, replaced = redact_patterns_counted(args.file.read_text(encoding="utf-8"))
    task = DefinitionTask(
        kind=args.kind,
        text=text,
        name=args.file.name,
        note=args.note,
        spec=json.loads(args.spec.read_text(encoding="utf-8")) if args.spec else None,
    )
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

            outcome = await draft_definition(
                open_runtime,
                args.workspace,
                task,
                provider=args.provider,
                model=args.model,
                connection=connection,
                on_event=write,
            )
            file.write(outcome.model_dump_json() + "\n")
    finally:
        if github_user is not None:
            await github_user.aclose()
        await db.dispose()
    print("\n".join(summary_lines(outcome)))
    print(f"secrets replaced: {replaced}; transcript: {args.out}")
    return 0 if outcome.status != "failed" else 1


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
    sys.exit(asyncio.run(_main(parse_args())))


if __name__ == "__main__":
    main()

# Plan: Ask a run why

Tools first, tried on a real stored run, then the job and the API, then the console. Each group leaves `main`-quality code: tests green, nothing half-wired in the UI.

## 1. Pattern redaction

- [ ] `packages/secrets/src/agentic_secrets/patterns.py`: `SECRET_PATTERNS` (GitHub `gh[pousr]_…` and `github_pat_…`, `sk-ant-…`, `sk-…` OpenAI-style, AWS `AKIA…`/`ASIA…`, Slack `xox[abpr]-…`, JWTs, PEM `-----BEGIN … PRIVATE KEY-----` blocks, `Authorization: Bearer …`, Atlassian `ATATT…`), `redact_patterns(text)` and `redact_patterns_json(value)`, each match replaced by `[REDACTED:<kind>]`.
- [ ] `schemas/fixtures/secret-patterns.json`: strings that must be redacted and look-alikes that must not (a SHA, a UUID, `sk-` in prose), with `tests/test_patterns.py` reading it.
- [ ] Export from `agentic_secrets/__init__.py`; no change to the existing live-secret `redact`.

## 2. The `run` tool server (tools first)

- [ ] `agentic_engine.tool_manifests`: `RUN_RECORD_MANIFESTS` and `RUN_RECORD_TOOLS` (`run.list_steps`, `run.list_turns`, `run.read_turn`, `run.read_output`, `run.read_diff`, `run.file_history`, `run.search_events`), private and untrusted, never `sends_out`, outside `PLATFORM_TOOLS`, `AGENT_TOOLS`, `READ_TOOLS` and the palette; a spec granting `run.*` gets `unknown_tool`. A registry test keeps the server, the set and the manifests in step.
- [ ] `agentic_store.run_record`: reads for a run up to `as_of_seq`: the steps in run order (key, kind, status, one line, active time, cost, turn count), a step's turns (first seq, last seq, one-line summary, call counts, paths written), one turn's events (14.2's `turn_of` cut rules, keyed by the turn's first seq), a step's output, a writer's saved diff (from `run_branches`, as `GET /runs/{id}/changes`), a path's writes (`run_writes` + `provenance_lines`), and an event search (`ILIKE` over payload text, newest first, capped at 50).
- [ ] `packages/tools/src/agentic_tools/run_record/`: `build_run_record_server(sessions, workspace_id, run_id, as_of_seq, session)` with `strict_tool` on every tool (intent `description`, unknown arguments refused, one example call, descriptions that say when to use each: lessons 16 and 17). Every answer goes through `redact_patterns_json`, compact JSON, 256 KB cap with `{truncated: true, text}`; refusals are fixed texts (`no step 'x' in this run`, `no turn at seq N`, `'x' is not a writer of this run`, `no writes recorded for 'path'`). `RecordSession` records every turn seq a tool returned. `open_run_record_tools(...)` connects it in memory as an `McpToolExecutor`.
- [ ] Fixtures for each answer shape in `schemas/fixtures/run-record/`, written by hand like the `architect/validate-*` ones; tests fail when a shape drifts.
- [ ] `agentic_worker.run_question`: `answer_question(sessions, workspace_id, open_runtime, *, run_id, question, anchor, conversation, provider, model, connection, on_event, cancelled) -> RunAnswer`, the request (`question_request`: node `run_question`, the seven tools sorted, `QUESTION_INSTRUCTIONS`, the run's repo and workflow in the context, input `<conversation>`, `<anchor>`, `<question>` with `<` escaped), the 20-call and 180 s limits, citations worked out from `RecordSession`, the answer text passed through `redact_patterns`.
- [ ] CLI `python -m agentic_worker.run_question_cli --workspace <id> --run <id> --provider copilot --question "..." --out <f>.jsonl`, writing every `AgentEvent` and the `RunAnswer`, outside the repo (they hold run content).
- [ ] **Spike:** run the CLI on Copilot on a real stored run with writers ("Why did <writer> change <file>?"), read every call, and write `specs/2026-12-20-ask-a-run-why/findings.md` (the order of calls, what the answer cited, tokens, time, whether the limits held). Change the instructions or tool descriptions from what it shows before group 3.

## 3. Store, job and recovery

- [ ] Alembic `0058_run_questions`: `run_questions` (id, workspace, `run_id` FK, `position` per run, `question`, `anchor` JSONB, `provider`, `model`, `copilot_connection_id`, `status` `queued|running|answered|failed`, `failure`, `answer`, `citations` JSONB, `turns_read` JSONB, `dropped_citations`, `usage` JSONB, `as_of_seq`, timestamps, lease (`worker_id`, `lease_expires_at`, `attempt`), `cancel_requested_at`) and `run_question_events` (`question_id`, `seq` from 1, `type`, `payload`, unique, append only).
- [ ] `agentic_store.run_questions`: `create_question` (locks the run's questions and raises `QuestionInProgressError`), `claim_question`, `append_question_event`, `finish_question`, `release_question`, `question_cancel_requested`, `earlier_questions` (the conversation), `requeue_stale_questions`, `question_spend(workspace_id, time_zone)`. Every read and write takes the workspace; a worker's writes name the worker. `run.question_asked` audit entry in `create_question`'s transaction.
- [ ] `agentic_store.queue`: `QUESTION_QUEUE = "questions:queue"`, `JobKind` gains `question`, `dequeue_job` waits on the three keys.
- [ ] `agentic_worker.question_jobs.process_question` (the `process_draft` pattern: events as they arrive without the deltas, lease heartbeat, cancel poll, fixed failure codes `provider_failed`, `timed_out`, `cancelled`, `tool_limit`, `run_not_found`, `internal_error`, `worker_lost`), wired into the worker loop and its queue sweep.

## 4. API

- [ ] `agentic_api/runs/questions.py`: `POST /runs/{id}/questions {question, anchor?: {path, start_line, end_line}, provider?, model?, copilot_connection_id?}` → `202` `QuestionView`; `422` `question_empty`, `question_too_long`, `anchor_invalid`, `copilot_connection_required`, `copilot_connection_not_found`; `409` `question_in_progress`, `run_not_started`, `copilot_needs_attention`. A follow-up keeps the conversation's provider.
- [ ] `GET /runs/{id}/questions` (in order, each a `QuestionView` with citations as `{seq, step}`), `GET /runs/{id}/questions/{qid}`, `GET …/{qid}/events?after_seq=`, `POST …/{qid}/cancel` (`202`, `409 question_finished`).
- [ ] `GET /workspaces/{id}/question-spend?time_zone=` → `{this_month, all_time}`, each `{questions, cost_usd, unpriced}`; `422` for an unknown IANA zone.
- [ ] Regenerate the OpenAPI client for `web/`.

## 5. Console panel

- [ ] `web/src/runs/questions/`: `api.ts` (TanStack Query, 2 s polling while a question is live), `ask-sheet.tsx` (`RunQuestionsSheet`), `question-turn.tsx` (the question, the live line with `Duration` and Stop, the answer through `AgentMessage` with `[turn N]` turned into links, "Turns used" or "Turns read" as rows with the step in mono, `Money` and `TokenCount`), `composer.tsx` (count to 2,000, Enter sends, Shift+Enter a new line, `ProviderChoice` on the first question, the anchor as a removable chip with `TruncatedPath`), `citations.ts` (pure: markers to links, a marker with no citation left as text).
- [ ] Run header: an "Ask about this run" action (`MessagesSquare`, `aria-label` when icon-only below 640 px) opening the sheet; `?ask=1` in the URL.
- [ ] Activity tab: `?turn=<seq>` scrolls to the turn whose events hold that seq, opens its work block and marks it (`aria-current`).
- [ ] Why list and `TurnPanel` (`why-list.tsx`, `TurnPanel`): "Ask about this" with the anchor and the prefilled question; in the Inbox it links to `/runs/<id>?ask=1&path=…&lines=4-9`.
- [ ] Settings › Limits and budgets: a "Run questions" `StatStrip` (this month, all time; `Money`, counts; "Some usage has no price" when `unpriced`), with its three states.
- [ ] `LoadingState`, `EmptyState` ("Ask why a step did what it did." with the composer focused) and `ErrorState` with Retry in the sheet; the turn rows use `focusable={false}` values.

## 6. Specs, docs and the real run

- [ ] `tech-stack.md`: "Run questions (14.4, API contract)" (tables, job, tools, redaction, citations, cost, endpoints), a Tool layer line for the `run` server and pattern redaction, the model line in "Agent runtime", a "Run console" entry for the panel and the Activity anchor, the audit row `run.question_asked`, and decisions-log rows (own tables vs the Architect's; pattern redaction; citations from the session).
- [ ] `roadmap.md`: 14.4's row gets its plan link. `CHANGELOG.md`: an `[Unreleased]` entry. `docs/`: the security model notes the pattern redaction and that the `run` tools cannot reach another run.
- [ ] The real Copilot run on the full stack (see validation), with a `lessons.md` entry if it shows something tests did not.

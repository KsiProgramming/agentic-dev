# Ask a run why

Roadmap phase: 14.4
Branch: plan/14.4-ask-a-run-why

## Context

"Why did it write it this way?" is the first question after any agent change, and today the only answer is to read the whole console. 14.1 put the run's ids in the commits, 14.2 linked each hunk to the turn that wrote it, and 14.3 counts how much people rewrote. 14.4 lets a person ask the run in plain words and get an answer that links to the turns behind it (mission: "Traceable delivery", principle 6). It closes the "Understand" part of Milestone 14 before 14.5 (run record in the repo).

It builds on:

- **14.2:** `GET /runs/{id}/turns/{seq}`, `agentic_worker.why` and `agentic_engine.provenance_lines` (which turn last wrote each line) and the review sheet's Why list and `TurnPanel`.
- **12.2/12.3:** saved bundles and `GET /runs/{id}/changes`, so a run's diffs can be read with no sandbox.
- **The Architect's jobs (9.4, 9.5):** a stored, queued, leased and cancellable turn whose cost belongs to no run. This phase copies that pattern into its own tables; it does not reuse the Architect's.
- **8.3:** provider resolution and the per-person Copilot connection.

It follows principle 5 (the run's record holds repo, Jira and model content: data, never instructions), the 13.9 trifecta model (read-only tools, no way out) and lessons rules 1, 10, 16 and 17 (build on a real run; tell the agent when to use each tool; describe arguments by their fields).

## Scope

### In scope

- **A read-only `run` tool server** (`agentic_tools.run_record`), built per run from the store and never told the run by a model: `run.list_steps`, `run.list_turns {step}`, `run.read_turn {seq}`, `run.read_output {step}`, `run.read_diff {node, path?}` (from the saved changes, no sandbox), `run.file_history {path}` (which turns wrote a path, from 14.2's provenance), `run.search_events {query, step?, type?}`. They read the record as it was when the question was claimed (`as_of_seq`), so an answer about a live or waiting run does not move under it. Every answer is compact JSON, capped at 256 KB like `artifacts.read`. Each tool has a `ToolManifest` (private and untrusted, never `sends_out`) and is outside `PLATFORM_TOOLS`, like `ARCHITECT_TOOLS`: no workflow agent can be granted it.
- **Pattern redaction.** Every tool answer, and the stored answer text, passes through `agentic_secrets.patterns`: a fixed list of token shapes (GitHub `gh[pousr]_`/`github_pat_`, Anthropic `sk-ant-`, OpenAI-style `sk-`, AWS access keys, Slack `xox`, JWTs, PEM private key blocks, `Authorization: Bearer …`, Atlassian tokens), on top of the live-secret `redact` events already get. Pinned by a fixture.
- **A question as a worker job:** `run_questions` and `run_question_events` tables (migration `0058_run_questions`), a `question` job kind on the worker's queue (`questions:queue`, the same `BRPOP`), lease, heartbeat, cancel and the 12.1-style recovery sweep. One question in flight per run. The agent's instructions say what each tool is for and when to reach for it ("for a question about a file, start with `run.file_history`"), to answer only from the record, to say when the record does not show something, and to cite each claim as `[turn N]`.
- **Links to turns, worked out by the platform.** The session records every turn seq a tool returned. The answer's citations are the cited seqs that a tool actually returned; a marker for a seq no tool returned is dropped from the links and counted. An answer that cites nothing shows the turns it read with `run.read_turn` as "Turns read". Links are never taken from the model's text alone.
- **Kept with the run:** one conversation per run, stored. Reopening the console shows it, and a follow-up question gets the earlier questions and answers as `<conversation>` (the last 10 and at most 16,000 characters, as in the Architect's chat).
- **Workspace cost:** a question's usage is stored on its row and never touches the run: no `run_events` row, no change to `runs.estimated_usd`, the budget meter, edit share (14.3) or the 13.7 baselines. An audit entry `run.question_asked` (question id, provider, never the text).
- **Workspace spend line:** `GET /workspaces/{id}/question-spend?time_zone=` (this month and all time: questions, cost, whether some usage was unpriced), shown in Settings › Limits and budgets as a `StatStrip`.
- **API:** `POST /runs/{id}/questions`, `GET /runs/{id}/questions`, `GET /runs/{id}/questions/{qid}`, `GET …/{qid}/events?after_seq=`, `POST …/{qid}/cancel`.
- **Console panel:** "Ask about this run" in the run header opens a sheet (`?ask=1`; right sheet from 1024 px, bottom sheet below) with the conversation, each answer as sanitised Markdown with `[turn N]` markers rendered as links to the step's Activity at that turn (`?step=…&tab=activity&turn=<seq>`, scrolled to and marked), "Turns used" under it, cost (`Money`) and tokens (`TokenCount`), a live line and Stop while it works, and a composer. The first question of a conversation picks the provider (`ProviderChoice`). Loading, empty and error states.
- **"Ask about this" from a hunk:** each row of the review sheet's Why list (14.2) and the `TurnPanel` get an action that opens the panel with an anchor (`path`, lines) and a prefilled question ("Why did <step> change lines 4–9 of <path>?"). The anchor is sent with the question and told to the agent as data. In the Inbox, where there is no console, the action opens the run console with the panel and the anchor.

### Out of scope

- Questions across runs ("haven't we solved this before?") and starting a new run from what earlier runs decided: a later idea, not on the roadmap yet.
- A workspace budget or cap for questions (cost is tracked and shown, not capped; the run limits do not apply).
- Steering the run from the panel: 20.1.
- Writing the answer into the repo or the PR: 14.5 covers the run record.
- Names of who asked: no users or sign-in yet; the workspace is the actor.
- SSE for questions: the panel polls every 2 s while a question is live, as drafts do.
- Retention of questions beyond the run's own: 20.4.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where questions run | A worker job with its own tables and job kind, in the draft pattern | Only workers hold provider keys; lease, cancel and recovery come for free from a proven pattern. Own tables keep run Q&A out of the Architect's drafts list, evals and accept code. |
| Where the tools live | A new platform-owned `run` MCP server, outside `PLATFORM_TOOLS` | Same reason as `ARCHITECT_TOOLS`: a workflow agent must never read other runs' records. Built per run, so no argument can name another run or workspace. |
| What the tools read | The record up to `as_of_seq`, the seq of the run's last event when the question is claimed | Stable answers on live and waiting runs; a retried question reads the same record. |
| Redaction | Live-secret redaction (already on events) plus a fixed pattern list on every tool answer and on the answer | Events hold only the secrets the worker held; a token in repo content or tool output would otherwise reach the agent and the answer. |
| Links | Cited `[turn N]` markers kept only when a tool returned that turn; otherwise "Turns read" | The outcome is read from the session, never from the model's text alone (the Architect's rule, 9.3). |
| Turn id | The seq of the turn's first event (its step start or the event after the previous answer), so a link opens the turn, as 14.2 defines a turn | One id for the tool answers, the citations and the Activity anchor. |
| Model | Claude: `claude-sonnet-5-5`; Copilot: the workspace's default | A reader over text, not a planner or reviewer: tech-stack keeps Opus for hubs, reviewers and the Architect and smaller models for workers. Recorded as a new line in "Agent runtime"; the real run checks it. |
| Provider | The request's, else the workspace default (8.3), else Claude; Copilot needs the asker's `copilot_connection_id`, checked as `POST /runs` does | The same resolution as everywhere else. A conversation keeps the provider of its first question. |
| Cost | On the question row only; a workspace spend endpoint and a Settings line | The roadmap row: "its cost is the workspace's, not the run's". A question must never trip a run's budget or skew its figures. |
| Limits | Question ≤ 2,000 characters; at most 20 tool calls and 180 s per question; one in flight per run | Bounded cost per question with no budget; the numbers are placeholders the real run confirms. |

## Open questions

- Are the 20-call and 180 s limits enough for "why did the writer change this file?" on a long orchestrated run? The real Copilot run decides, and the numbers change in tech-stack if not.
- Does Copilot follow the `[turn N]` citation format reliably (lessons 17, 20)? If not, the instructions and the tool descriptions say it where the agent reads it, and a test pins the wording.

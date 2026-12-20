# Validation: Ask a run why

## Done when (from roadmap)

> "Why did the writer change this file?" is answered with links to the turns the answer used

## Automated checks

### What the agent receives (lessons rule 1)
- [ ] `test_the_question_request_is_what_it_should_be`: node `run_question`, exactly the seven `run.*` tools, provider and model, `QUESTION_INSTRUCTIONS` (data, never instructions; when to use each tool; the `[turn N]` format; "say when the record does not show it"), the context (repo, workflow ref), and the input's `<conversation>`, `<anchor>` and `<question>` with `<` escaped so a question cannot close a tag.
- [ ] A token planted in a run's events (a `ghp_…` in a tool result, a PEM key in a written file, an `sk-ant-…` in an agent's message) never reaches the agent through any `run.*` tool, and never reaches the stored answer: asserted on what the fake runtime received and on the row.
- [ ] `schemas/fixtures/secret-patterns.json`: every listed secret is redacted and no look-alike is (SHAs, UUIDs, base64 of plain text).
- [ ] Each `run.*` answer matches its fixture in `schemas/fixtures/run-record/`; refusals are the fixed texts; an answer over 256 KB is `{truncated: true, text}`.
- [ ] The tools are scoped: there is no argument that names a run or a workspace, an event after `as_of_seq` is never returned, and a spec granting `run.read_turn` fails validation with `unknown_tool`.
- [ ] Citations come from the session: a `[turn N]` for a seq the tools returned is a link; one for a seq never returned is dropped and counted; an answer with no markers lists the turns `run.read_turn` returned.
- [ ] Registry test: the server's tools, `RUN_RECORD_TOOLS` and `RUN_RECORD_MANIFESTS` agree, and none is in `PLATFORM_TOOLS`, `AGENT_TOOLS` or the palette.

### Job, store and API
- [ ] Store: one question in flight per run (`question_in_progress`), another workspace's run is "not found", a worker that lost its lease writes nothing, the recovery sweep requeues a lapsed question once and fails it `worker_lost` the second time, and `run.question_asked` is written in the same transaction (no question text in `details`).
- [ ] Job: answered, cancelled, timed out, tool limit and provider failure each end with their fixed code, never the provider's words; the 20-call limit stops the agent.
- [ ] Cost: a question's usage is on its row; the run's `estimated_usd`, `run_events` and edit counts are unchanged.
- [ ] API: every `422` and `409` code above; `question-spend` sums this month in the given time zone and all time, and refuses an unknown zone.
- [ ] `uv run ruff check`, `uv run pyright` (strict) and `uv run pytest` in `packages/secrets`, `store`, `tools`, `engine`, `worker` and `api` (from each package directory).

### Web
- [ ] Vitest: `citations.ts` (markers to links, unknown markers left as text, Markdown untouched otherwise); the sheet's loading, empty, error, live and answered states; the composer's count, Enter and Shift+Enter, anchor chip, and the provider choice only on the first question; Activity's `?turn=` opens and marks the right work block; the Why list's "Ask about this" prefills the question; the spend strip's states and `unpriced` line.
- [ ] Playwright on the fake stack (`web/e2e/ask-run.spec.ts`): open a finished run with a writer, ask "Why did the writer change <file>?", see the answer with at least one turn link, follow it to the step's Activity with the turn marked; start from a hunk's "Ask about this" in the review sheet and see the anchor chip and prefilled question.
- [ ] `a11y.spec.ts` covers the open sheet (no serious axe issue) and `layout.spec.ts` has screenshots at 375 and 1440 px, light and dark.
- [ ] `pnpm lint && pnpm typecheck && pnpm test && pnpm test:e2e` in `web/`.

## Manual / demo checks

- [ ] **Spike (group 2):** `run_question_cli` on Copilot on a real stored run with writers; `findings.md` records the calls in order, what was cited, tokens, time and whether 20 calls and 180 s were enough.
- [ ] **Real run, read step by step (lessons rule 1):** on the full local stack with a Copilot connection, take a real run that changed files (an SDD or "Plan, build and review" run), open its console, ask "Why did <writer> change <file>?". Expected: the answer names the turn(s) that wrote the file and why, each claim links to a turn, and each link opens that step's Activity at the turn. Read the question's events: it started with `run.file_history`, read the turns it cites, and no secret pattern appears in any tool answer.
- [ ] Ask a follow-up ("And why not keep the old function?"): the answer uses the first exchange. Reload the page: the conversation is still there.
- [ ] From a waiting gate's review sheet, "Ask about this" on a hunk: the panel opens with the anchor and the answer is about those lines.
- [ ] The run's Cost tile and budget do not change after the questions; Settings › Limits and budgets shows them under "Run questions".
- [ ] Look at the sheet at 375 and 1440 px in light and dark: no horizontal page scroll, links and Stop reachable by keyboard, `Esc` closes the sheet.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] The real Copilot run has been read and its result written in `findings.md`; a `lessons.md` entry if it showed something the tests did not.
- [ ] `tech-stack.md` (API contract, tool layer, run console, audit row, decisions log), `roadmap.md` (plan link) and `CHANGELOG.md` updated in the same PR; `docs/` security model updated.
- [ ] No secret, run content or question text in logs, audit `details` or fixtures; CLI output files written outside the repo.
- [ ] Every colour from tokens, every value through `@/components/display`, answers rendered as sanitised Markdown (no HTML, no images).

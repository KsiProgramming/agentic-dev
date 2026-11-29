# Plan: POST /architect/drafts: Assisted mode, rationale per node

The order is contract first, then store, worker, API and web. Each group leaves the repo working and its tests green. Before group 1, read `specs/lessons.md` (rules 1, 16 and 17), the 9.3 plan and `findings.md`, `specs/tech-stack.md` → "Architect tools" and "Architect drafts", and, before group 6, the UI design system section, `design-language.md` and `web/AGENTS.md`.

## 1. Rationale in the spec

- [x] `agentic_engine.spec.models`: a shared node base with an optional `rationale` (one line, at most 200 characters, stripped, no newlines). Every node kind takes it; `ReviewOf` and the other sub-models do not.
- [x] `scripts/export_workflow_schema.py`: write the JSON Schema and the architect fixtures again (`primitives.json`, `primitive-agent.json`). The catalog stays under its 16 KB cap (`list_primitives` test).
- [x] The engine never reads it: a test builds the `AgentRequest` of an agent node with a rationale and asserts the text is in no field. The same goes for a reviewer, a hub and a router classifier.
- [x] Older stored specs without `rationale` still load (a test on a fixture spec).
- [x] `setParam` reaches `rationale` on any node (a graph-ops test), so a person and the Architect set it the same way.

## 2. The draft requires a rationale

- [x] `agentic_tools.architect.check_ops(..., require_rationale=False)`. When it is true, each node added by the batch (an `addNode` node and every node inside it, and the container a `wrap` makes) without a non-empty `rationale` adds a `ValidationIssue` `missing_rationale` with its `node_id`. `valid` is false while one remains.
- [x] `DraftSession`/`propose_ops` pass `require_rationale=True`. `validate` keeps the default, so its answers and fixtures are unchanged.
- [x] `OPS_REFERENCE`: `rationale` is listed in `addNode`'s node fields, with an example. `ARCHITECT_INSTRUCTIONS`: one line on every node you add, saying why it serves the goal, for the person reviewing; plain text, at most 200 characters.
- [x] A new fixture `schemas/fixtures/architect/propose-missing-rationale.json`. The tools tests cover: a batch with one node missing its rationale fails its round and names it; the corrected batch passes; `validate` on the same ops is valid.
- [x] `agentic_worker.architect_draft` (CLI) prints each node's rationale under the rounds, so the CLI and the page agree.

## 3. Store: drafts, events and the queue

- [x] An Alembic migration in `packages/api/alembic/versions/` adds two tables:
  - `architect_drafts`, with the columns in requirements and an index on `(workspace_id, created_at desc)`;
  - `architect_draft_events` (`draft_id`, `seq`, `type`, `payload`, `created_at`, unique `(draft_id, seq)`).
  - `test_migrations.py` covers both.
- [x] `agentic_store.architect_drafts`:
  - `create_draft`, `get_draft(workspace_id, id)` and `list_drafts(workspace_id, cursor, limit)`;
  - `claim_draft` (lease, attempt + 1) and `renew_lease`;
  - `append_event`, `record_round` and `finish_draft(result)`;
  - `request_cancel`, `cancel_requested` and `mark_accepted`.
  - Every read and write takes the workspace, in the pattern of `repo_profiles`.
- [x] `agentic_store.queue`: `ARCHITECT_QUEUE = "architect:queue"`, `enqueue_draft` and `requeue_stale_drafts`:
  - a `queued` draft with no lease is pushed again past the threshold;
  - a `running` draft with a lapsed lease is queued again on attempt 1, or failed with `worker_lost` on attempt 2.
  - The store tests use Testcontainers.

## 4. Worker: run a draft as a job

- [x] `agentic_worker.main`: wait on `RUN_QUEUE` and `ARCHITECT_QUEUE` together, and send an id to its handler by the key it came from. The draft sweep runs with the run sweep.
- [x] `agentic_worker.architect_jobs.run_draft(draft_id)`:
  - claim the draft;
  - open the Copilot connection like a run's;
  - call 9.3's `propose_ops` with `on_event`, which appends each event, and an `on_round` hook (added to `DraftSession`), which records each round as its answer returns;
  - renew the lease;
  - check `cancel_requested` every `CANCEL_POLL_S` and cancel the runtime (`failure: cancelled`);
  - finish with the `ArchitectDraft`.
  - A `WorkflowNotFoundError` (the base was deleted after `POST`) ends the draft as `failed` with a fixed code, and the worker keeps serving.
- [x] Worker tests on the fake runtime, which scripts `propose_ops` calls:
  - valid in round 1, and valid in round 2 after `missing_rationale`;
  - `invalid` after 3 rounds, and `no_proposal`;
  - a provider failure;
  - cancel while running;
  - a lease that lapses mid-draft starts it again once, then fails with `worker_lost`;
  - events are ordered with no gaps.

## 5. API: drafts, cancel and accept

- [x] `agentic_api.architect` routes and Pydantic models (`DraftCreate`, `DraftView`, `DraftRow`, `DraftAccept`), mounted in `app.py`:
  - `POST /architect/drafts` checks the repo, the base, the provider (8.3's choice when unset) and the Copilot connection, the same way `POST /runs` does, then stores the draft, enqueues it and returns `202`;
  - `GET` (one draft, its events, the list);
  - `POST .../cancel`.
- [x] `POST /architect/drafts/{id}/accept`:
  - check the draft's status and that it is not accepted yet;
  - check the ops again through `check_ops`;
  - for a new base, create the workflow and its version through the store's workflow code, so the version stores the draft's ops and base;
  - for an edit, apply the ops as `PATCH` does at the draft's `base_version` (`409` when it is stale);
  - `mark_accepted` in the same transaction;
  - write the existing workflow audit entries with the draft id.
- [x] API tests (`packages/api/tests/test_architect_drafts.py`; run from `packages/api`):
  - the `202` and `422` shapes and codes;
  - `404` for another workspace's draft;
  - list order and cursor;
  - cancel `202` and `409`;
  - accept: new and edit, `409` stale, `409` not valid, `409` already accepted, `409` no longer valid (a Copilot connection removed between the draft and accept; there is no unpublish, publications are append-only);
  - the accepted version validates through `POST /workflows/{id}/validate` and runs through `POST /runs` on the fake runtime.
  - A test in the same file (`test_accept_and_patch_give_the_same_spec`) shows a stored draft's ops applied with `PATCH` and with accept give the same spec; `test_architect_roundtrip.py` only gained rationales on its ops.
- [x] The OpenAPI-generated web client types are updated (`web/src/api`).

## 6. Web: the goal sheet and the draft page

- [x] `web/src/architect/`:
  - `api.ts` (react-query hooks; poll every 2 s while `queued` or `running`);
  - `status.ts` (draft status to a `StatusBadge` variant and label; the mapping is recorded in tech-stack);
  - `goal-sheet.tsx`;
  - `draft-view.tsx`;
  - `draft-nodes.tsx` (each node of `spec`: its kind, id and rationale as text, nested nodes indented);
  - `draft-activity.tsx` (reuse 11.8's work blocks if they take events as data; otherwise an ordered list of tool calls and messages).
- [x] `web/src/templates/template-gallery.tsx`: a "Describe a goal" card beside "Blank canvas", which opens the goal sheet.
- [x] `web/src/app/workflows/drafts/[id]/page.tsx`:
  - a `PageHeader` (the goal, the status, Cancel or "Create workflow");
  - a `StatStrip` (rounds, `Duration`, `TokenCount`, `Money`);
  - the nodes with their rationale;
  - the issues or op error;
  - the final text as sanitised Markdown;
  - the Activity list;
  - the three states.
  - "Create workflow" accepts (with a name for a new base) and navigates to `/workflows/{id}`. A `409` shows its message, and a stale base offers a new draft.
- [x] `web/src/workflows/workflows-view.tsx`: a "Drafts" section or tab with compact rows that link to the page. On mobile, the rows are cards.
- [x] Vitest tests for the sheet's validation, the status mapping, the node list (a rationale is shown as text, never as HTML) and the page's states. A Playwright `architect.spec.ts` on the e2e stack with the fake runtime: describe a goal, the draft becomes valid, create the workflow, the canvas opens and the side panel shows a rationale. The draft page is added to `layout.spec.ts` and `a11y.spec.ts`.

## 7. Real run, specs and changelog

- [ ] Rebuild the worker and the API on the local stack (the local e2e and sandbox cautions in memory apply: never run `packages/sandbox/tests` whole). On a personal Copilot connection, draft three goals against `KsiProgramming/GildedRoseKata` from the page, reusing 9.3's goals: two new workflows and one edit of a copy of `generate-docs`.
- [ ] Read each draft's Activity on the page step by step: the order of tool calls, the rounds and their issues, and whether every added node's rationale says why it serves the goal and matches its node. Accept each draft, open it on the canvas and validate it.
- [ ] `findings.md` in this folder:
  - a table of goals, rounds, issue codes, tokens, cost, time and the models Copilot reported;
  - how many rounds `missing_rationale` cost;
  - whether drafting without a profile mattered;
  - what was not shown.
- [x] tech-stack:
  - "Architect drafts (API contract)" gains the endpoints, the tables, the queue, the recovery and accept;
  - the spec model gains `rationale`;
  - the UI design system gains the draft page and the status mapping;
  - decisions log rows for the queued job, the rationale in the spec, `missing_rationale`, accept and the single retry.
- [x] roadmap: the 9.4 row links this plan. `CHANGELOG.md` has its entry under `[Unreleased]` (the PR link is filled in when the PR is opened).
- [ ] A lessons entry, if the real run shows something the tests did not.

## Status of the build (2026-11-29)

Groups 1 to 6 and the spec, roadmap and changelog items of group 7 are built, with their unit and integration tests passing. **Not done, and needing a person:**

- The first two items and the `findings.md` of group 7: the real run on a personal Copilot connection against `KsiProgramming/GildedRoseKata`, read step by step on the draft page, and the findings it gives (lessons rule 1).
- `pnpm test:e2e` was written (`architect.spec.ts`, the draft page and goal sheet in `layout.spec.ts` and `a11y.spec.ts`) but **not run**: it needs the local e2e stack, which must not run beside the dev stack (memory: it deletes the dev stack's waiting runs).
- The stack's fake agents hand in a canned draft (`ArchitectFakeRuntime`), tested against the real `propose_ops` and store; the e2e specs depend on it.

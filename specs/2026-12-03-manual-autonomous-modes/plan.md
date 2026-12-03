# Plan: Manual and Autonomous modes

Contract first, then the hand-off, then the screens (the user's order). The project works after every group.

## 1. Contract and specs

- [ ] tech-stack → "Architect drafts (API contract)": add the following, and remove 9.7 from "Not in 9.4":
  - `mode` values;
  - `budget_usd`;
  - the three `422` refusals;
  - the hand-off;
  - the guardrails in order;
  - `launch {started, reason}`;
  - `run`.
- [ ] tech-stack → "Threads and chat turns": `mode` on threads; Manual turns (tools without `propose_ops`, `MANUAL_INSTRUCTIONS`, always `answered`); the refusal of `autonomous` on threads.
- [ ] tech-stack → run summaries: `trigger: architect` and `architect_draft_id`. Settings: `allow_autonomous`.
- [ ] tech-stack → UI design system: the goal sheet's mode choice, the draft page's "Started run" and reason, the chat pane's mode, the trigger text.
- [ ] tech-stack → decisions log: the rows of requirements.md.
- [ ] mission.md: the Autonomous v1 decision gains "only from a template, within a budget, when the workspace allows it".
- [ ] roadmap.md: the 9.7 row links this plan. `CHANGELOG.md`: an entry under `[Unreleased]`.

## 2. Store and migration

- [ ] Alembic `packages/api/alembic/versions/0050_architect_modes.py`:
  - `architect_drafts`: the `mode` check widens to `manual | assisted | autonomous`; add `budget_usd` (Numeric, null), `launch` (JSONB, null) and `run_id` (FK `runs`, null, unique);
  - `architect_threads`: add `mode` (default `assisted`);
  - `runs`: add `architect_draft_id` (FK, null); `trigger` gains `architect` wherever it is checked;
  - workspace policy: add `allow_autonomous` (bool, default false).
- [ ] `agentic_store/models.py`: the new columns.
- [ ] `agentic_store/runs.py`: split `create_run` into `create_run_in(session, …)` plus the wrapper that opens the transaction, the same way `create_workflow_in` is split. Add `trigger="architect"` and `architect_draft_id`. Every existing caller keeps its behaviour (tests unchanged).
- [ ] `agentic_store/architect_drafts.py`:
  - `launch_draft(session, workspace_id, draft_id, worker_id, …)`: lock the draft row; return early if `run_id` is set; `accept_draft`'s new-base path; `create_run_in`; set `run_id` and `launch`, all in the caller's transaction;
  - `record_launch_refused(…, reason)`.
- [ ] Policy: `allow_autonomous` read and written through the workspace policy store (`agentic_store/policy.py`).
- [ ] Store tests:
  - launch creates exactly one workflow (v1 template, v2 ops) and one queued run, linked both ways;
  - a second launch is a no-op;
  - a lost lease writes nothing;
  - `create_run_in` matches `create_run` for every existing caller.

## 3. Worker hand-off

- [ ] `agentic_worker/architect_jobs.py`: after `process_draft` ends a draft `valid` with `mode == "autonomous"`, run `autonomous_guardrails(draft, estimate, budget, spec)`. It is pure and returns `None` or a reason, checking in order: `not_from_template`, `unpriced`, `over_budget`, `needs_input`. Then:
  - if a guardrail fails: `record_launch_refused`;
  - if they all pass: `launch_draft` in one transaction, mapping `PolicyViolationError` and `ProviderGapError` to `run_refused`; after the commit, `enqueue_run`.
- [ ] The run's input is the goal text, its repo the draft's repo with no ref, and its provider, model and Copilot connection the draft's. The budget is the draft's `budget_usd`, else the workspace's, resolved when the draft was posted and stored on the draft.
- [ ] `fake_scripts.py`: an Autonomous goal draft that searches templates and proposes from `generate-docs` with rationales.
- [ ] Worker tests:
  - each guardrail's reason;
  - valid → run queued and enqueued;
  - `invalid`, `no_proposal`, `failed` and cancelled → no run;
  - a worker killed between commit and enqueue → the 12.1 sweep queues the run;
  - the started run, on the fake runtime, stops at its PR gate (`gate_waiting`) and nothing is pushed.

## 4. API

- [ ] `agentic_api/architect/models.py`: `mode` takes `autonomous` and `manual`; `budget_usd`; `DraftView` gains `mode`, `budget_usd`, `launch` and `run`; `ThreadRow` and `ThreadView` gain `mode`.
- [ ] `agentic_api/architect/routes.py`, `POST /architect/drafts`:
  - `autonomous_disabled`, `autonomous_needs_new_base` and `autonomous_needs_budget`, checked before anything is stored;
  - the resolved budget stored on the draft.
- [ ] `POST /architect/threads` takes `mode: manual | assisted` and refuses `autonomous`. `.../messages` uses the thread's mode.
- [ ] `agentic_api/runs`: summaries carry `trigger: architect` and `architect_draft_id`.
- [ ] `agentic_api/workspaces/routes.py`: the policy `GET` and `PUT` carry `allow_autonomous`.
- [ ] API tests: each refusal, the views, the policy round trip, and a run's trigger in `GET /runs` and `GET /runs/{id}`.
- [ ] Regenerate the OpenAPI client types the web uses.

## 5. Manual mode

- [ ] `agentic_worker/architect.py`:
  - `MANUAL_INSTRUCTIONS`;
  - `architect_manual_request` (the draft tools without `propose_ops`, the base as `<base-workflow>`, the conversation as in 9.5);
  - `process_draft` picks the request by the turn's mode. A Manual turn ends `answered`, even when the model tries a tool it does not have.
- [ ] Tests:
  - `test_the_manual_request_is_what_it_should_be` (the tools, the instructions, the input);
  - a Manual turn on the fake runtime ends `answered` with no ops.

## 6. Web

- [ ] `web/src/architect/goal-sheet.tsx`:
  - the mode choice (Draft for review, Draft and run, Build it yourself). Draft and run appears only when the policy allows it and the base is "New workflow";
  - the budget field through `Money`'s input conventions;
  - refusals on their fields (`fieldOfRefusal`).

  Build it yourself creates the blank workflow and goes to `/workflows/{id}?architect=1&mode=manual` with the goal in the composer.
- [ ] `web/src/architect/draft-view.tsx`:
  - the mode in the metadata;
  - "Started run" with `IdChip` and **Open run** when `run` is set;
  - the `launch.reason` sentence (`launchText` in `status.ts`) above Create workflow.
- [ ] `web/src/architect/chat-pane.tsx` and `thread.ts`: "New conversation" with Suggest only / Propose changes; the mode in the pane header; a Manual thread never renders a proposal block.
- [ ] Trigger text (`@/runs/trigger` and the runs list): "Architect · draft <id8>" linking to `/workflows/drafts/{id}`.
- [ ] `web/src/settings/run-limits.tsx`: the `allow_autonomous` switch with its line, saved from the existing sticky bar.
- [ ] Unit tests beside each file. The e2e spec, on the fake Architect:
  - goal sheet → Draft and run → draft page shows Started run → the run console waits at its PR gate;
  - a Manual chat answers with no proposal;
  - the switch hides Draft and run.

## 7. Real run and wrap-up

- [ ] On the dev stack with Copilot, run Generate docs once by hand on a real repo, so it has baselines.
- [ ] Turn on the switch. From the goal sheet, "Draft and run" a docs goal on the same repo with a budget.
- [ ] Read the draft's Activity and the run step by step in the console:
  - the Architect starts from the template;
  - the estimate is priced and fits the budget;
  - the run starts with no person accepting the draft;
  - the run waits at its PR gate.
- [ ] Do the same with a goal that falls back (no template fits) and see the reason.
- [ ] Open a Manual thread on that workflow and read the turn.
- [ ] Write `findings.md` in this folder; add a lessons entry if the run shows what tests missed.
- [ ] Open the PR with the `open-pr` skill.

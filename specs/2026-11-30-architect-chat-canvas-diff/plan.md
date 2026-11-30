# Plan: Architect chat docked to the canvas, proposed ops shown as a diff

Work goes contract first: the request the Architect receives is pinned before any UI is built on it. Each group leaves the project working, with its tests green.

## 1. The contract in the specs

- [x] tech-stack "Architect drafts (API contract)": add a "Threads and chat turns (9.5)" subsection with:
  - the `architect_threads` table and the new draft columns (`thread_id`, `kind`, `pending_ops`, `decision`, `decided_at`) and the `answered` status;
  - the request a turn sends (the tags, their order and the caps);
  - the endpoints and their codes, and the change model (kinds, ids, dependencies).
- [x] tech-stack "Workflows and graph operations": `PATCH`'s optional `architect_turns`, and its audit detail.
- [x] tech-stack UI design system: an "Architect chat (9.5)" section covering the pane and its tabs, the turn list, the proposal block, the preview and how it is locked, the rationale tooltip, the states, and how Create and Open workflow land on the canvas with the thread open.
- [x] design-language: the `diff-added` edge on a proposed card, and the `diff-removed` marker in the removed list.
- [x] Decisions log rows for the decisions in `requirements.md`.
- [x] roadmap: the 9.5 row links `specs/2026-11-30-architect-chat-canvas-diff/`.

## 2. Store: threads, turns and decisions

- [x] Alembic `0049_architect_threads`:
  - [x] `architect_threads`: id, `workspace_id`, `workflow_id` (nullable), `repo`, `provider`, `model`, `copilot_connection_id`, `created_at`, with an index on `(workspace_id, workflow_id, created_at)`.
  - [x] New columns on `architect_drafts`: `thread_id` (FK), `kind` (`goal` | `message`, check), `pending_ops` (JSONB, nullable), `decision` (JSONB, nullable), `decided_at`.
  - [x] The status check gains `answered`.
  - [x] Backfill: one thread per existing draft, bound to `accepted_workflow_id` where the draft was accepted, or to `base_workflow_id` for an edit draft. Then `thread_id` becomes `NOT NULL`.
- [x] `agentic_store.architect_drafts`:
  - [x] Thread functions: `create_thread`, `get_thread` (with its turns in order), `list_threads(workflow_id=)`, `bind_thread`.
  - [x] `create_turn`: refuses with `TurnInProgressError` while the thread's last turn is `queued` or `running`, in the same transaction, with the thread's row locked.
  - [x] `record_decision`: once only (`DecisionRecordedError`).
  - [x] `accept_draft` binds the thread to the workflow it creates or edits.
  - [x] `create_draft` takes `kind`, `pending_ops` and a thread.
  - [x] `StoredDraft` gains `thread_id`, `kind`, `pending_ops`, `decision`.
- [x] `packages/store/tests/test_architect_drafts.py`:
  - [x] the backfill;
  - [x] one turn at a time (two concurrent `create_turn` calls, one wins);
  - [x] a decision is recorded once;
  - [x] another workspace's thread is not found;
  - [x] accept binds the thread.

## 3. Worker: the turn's base, its request and `answered`

- [x] `agentic_tools.architect`: `DraftBase` gains `pending_ops`, accepted only with `workflow_id`. `DraftSession.open` applies them with `apply_graph_ops` to the stored version and raises `PendingOpsError` with the op error when they do not apply. Tests in `packages/tools/tests/test_architect_server.py`.
- [x] `agentic_worker.architect`:
  - [x] `CHAT_INSTRUCTIONS` (the chat section added to `ARCHITECT_INSTRUCTIONS`).
  - [x] `conversation_text(turns)`: the earlier turns, the decisions in words, the 2,000-character and 16,000-character caps, the last 10 turns and the "N earlier turns left out" note.
  - [x] `architect_turn_input(conversation, message, base_spec)` with `<conversation>`, `<message>` and `<base-workflow>`, `<` escaped in all three.
  - [x] `architect_turn_request(...)`.
  - [x] `propose_ops` takes a `kind`, and a `message` turn with a final text and no proposal ends `answered`.
- [x] `agentic_worker.architect_jobs.process_draft`: a `message` turn loads its thread's earlier turns from the store, oldest first, and builds the turn request. A base whose pending ops no longer apply ends `failed` with 9.4's `base_not_found` before any model call. The code now also covers "the base no longer applies", and no new code is added.
- [x] `packages/worker/tests/test_architect.py`:
  - [x] `test_a_chat_turn_request_is_what_it_should_be`: node, tools, instructions, the three tags in order, the base with the pending ops applied, and the history's decisions in words;
  - [x] the caps (a long answer is cut, the eleventh-oldest turn is dropped with the note);
  - [x] a message, a rationale and an earlier answer that hold `</message>` or `</conversation>` cannot close their tag;
  - [x] `test_no_request_contains_a_rationale` still passes (the base's rationales reach the Architect, never a run's agent).
- [x] `packages/worker/tests/test_architect_jobs.py`:
  - [x] a turn runs on its thread's provider and connection;
  - [x] a question ends `answered`;
  - [x] a turn whose pending ops no longer apply fails before the provider is called;
  - [x] recovery and cancel work for a turn as for a draft.
- [x] `agentic_worker.fake_scripts`: the fake Architect answers a message ending in "?" with text only, and any other message with the canned three-change proposal on the turn's base.

## 4. API: messages, threads, decisions

- [x] `agentic_api.architect.models`:
  - [x] `DraftView` gains `thread_id`, `kind`, `pending_ops` and `decision`;
  - [x] new models: `MessageIn`, `ThreadIn`, `ThreadView`, `ThreadRow`, `DecisionIn`;
  - [x] the base model takes `pending_ops` only with `workflow_id`.
- [x] `agentic_api.architect.routes`:
  - [x] `POST /architect/drafts/{id}/messages` and `POST /architect/threads` (provider, Copilot and repo checks shared with 9.4's `POST`), each pushing the turn on `architect:queue`;
  - [x] `GET /architect/threads?workflow_id=` and `GET /architect/threads/{id}`;
  - [x] `POST /architect/drafts/{id}/decision`;
  - [x] the codes from `requirements.md` (`message_empty`, `message_too_long`, `pending_ops_invalid`, `workflow_not_found`, `turn_in_progress`, `thread_other_workflow`, `decision_recorded`, `no_proposal`).
- [x] `agentic_api.workflows`: `PATCH` takes `architect_turns`, checks that each is a draft of this workspace (`422 unknown_turn`), and writes them into `workflow.updated`'s details.
- [x] Regenerate the OpenAPI client (`web/src/lib/api` per the repo's script).
- [x] `packages/api/tests/test_architect_drafts.py`: every route, every code, workspace scoping, and pending ops refused when they do not apply. `test_architect_roundtrip.py`: a thread from a goal draft, accept, a message on the workflow, a decision, then `PATCH` with `architect_turns` and its audit entry.

## 5. Web: changes, as pure functions

- [x] `web/src/architect/changes.ts`:
  - [x] `groupChanges(ops, before)` returns changes `{id, kind, nodeId, opIndexes, dependsOn, rationale}`, the kinds and rules in `requirements.md`;
  - [x] `withDependencies(selected, changes)` and `withoutDependents(...)`;
  - [x] `opsOf(selected, changes, ops)` keeps the original order;
  - [x] `applySelection(spec, ops)` uses `applyOps` and returns the spec or the refusal.
- [x] `web/src/architect/changes.test.ts`:
  - [x] every kind;
  - [x] a `setParam` on an added node is part of its Add;
  - [x] a dependency is pulled in and a dependent dropped;
  - [x] a subset that does not apply returns its reason;
  - [x] the fake stack's three-change proposal, as a fixture shared with the worker (`schemas/fixtures/architect/chat-proposal.json`).
- [x] `web/src/architect/thread.ts`: TanStack Query hooks for the thread, sending a message, starting a thread and the decision, polling every 2 s while a turn is live. `decisionText(decision)` gives "Accepted 2 of 3 changes" or "Rejected".
- [x] `web/src/architect/status.ts`: `badgeOfDraft` maps `answered` to Succeeded, labelled "Answered". For a turn, `failureText` reads `base_not_found` as "The workflow changed since you asked; ask again."

## 6. Web: the pane, the preview and the rationale

- [x] `web/src/architect/chat-pane.tsx` (`ArchitectChat`):
  - [x] the turn list, with the running line from the latest event and Stop;
  - [x] `AgentMessage` for answers, with rounds and `Money`;
  - [x] `ProposalBlock`: the change list with checkboxes, "also adds…", rationale as text, issues or op error, and Accept all, Accept selected (N) and Reject;
  - [x] the composer (count, Enter and Shift+Enter, disabled while live; repo and `ProviderChoice` for a new thread), and New conversation;
  - [x] `LoadingState`, `EmptyState` and `ErrorState`.
- [x] `web/src/workflows/builder.tsx`:
  - [x] the right-hand pane gains underline tabs "Architect" and "Step" from 1024 px, and a sheet below;
  - [x] the header gets an "Ask the Architect" sparkles button, and `?architect=1` opens the pane;
  - [x] the preview: while a proposal is undecided, draw `applySelection(spec, chosen ops)`, mark cards with `diffSpecs` and `DiffBadge` (plus the `diff-added` edge), list the removed nodes in the change summary, show "Changed by the proposal" in the side panel, and disable the edit menus with the reason;
  - [x] accepting adds one `Edit` ("Architect: …") and records the decision. Rejecting records it and drops the preview;
  - [x] when the canvas changed since the turn was sent, the proposal is re-checked and "ask again" offered;
  - [x] Save sends `architect_turns` for the turns whose edits remain.
- [x] The rationale tooltip on builder cards (the card renderer in `builder.tsx`): an info icon with `aria-label="Why this step"`, built on `@/components/ui/tooltip`, opening on focus and hover.
- [x] `web/src/architect/draft-view.tsx`: Create workflow and Open workflow go to `/workflows/{id}?architect=1`, and the pane opens on the draft's thread.
- [x] Unit tests:
  - [x] `chat-pane.test.tsx`: the states, a question answered with no proposal, ticking and dependencies, Accept selected disabled with a reason, and an answer rendered as text (no raw HTML);
  - [x] `builder.test.tsx`: the preview marks cards, menus are locked while previewing, Accept is one undo step, Reject leaves nothing, Save sends `architect_turns`, and the rationale tooltip opens on focus.
- [x] `pnpm lint && pnpm typecheck && pnpm test` green.


> **State when the code was built (2026-11-30):** groups 1 to 6 are done and green locally (store, tools, worker, API, `pnpm lint`, `pnpm typecheck`, `pnpm test`). The Playwright specs of group 7 are written but were not run: no local stack was up, and starting one would have swept the sandboxes of the dev stack's waiting runs (memory: e2e stack sweeps sandboxes). Group 8, the real runs on Copilot and Claude and `findings.md`, needs credentials and a person reading each turn, so it is not done. The phase is not marked done until both are.

## 7. End to end on the fake stack

- [x] `web/e2e/architect-chat.spec.ts` (written; not run, see below):
  - [x] a goal draft, then Create workflow, which lands on the canvas with the thread open;
  - [x] "why 6 workers?" is answered with no proposal;
  - [x] "add a reviewer before the PR" shows three changes and the preview marks the cards;
  - [x] ticking the dependent change ticks the reviewer;
  - [x] Accept selected (2 of 3) adds one unsaved edit, which Undo removes. Accepting again on a new turn and saving stores version 3, with `architect_turns` in the audit log;
  - [x] a second proposal is rejected;
  - [x] an unsaved canvas edit before a message is part of the turn's base.
- [x] `a11y.spec.ts` and `layout.spec.ts` (written; not run) cover the canvas with the pane open and a proposal previewed, at 375, 768 and 1440 px, light and dark.
- [ ] `pnpm test:e2e` green locally. Do not run `packages/sandbox/tests` whole (memory: it sweeps the dev stack).

## 8. Real runs and wrap-up

- [ ] On the local stack with a real repo that has a stored profile, run the AC-4 journey on **Copilot**:
  1. a goal draft, then Create workflow;
  2. a question ("why does it have N steps?");
  3. a change ("add a performance reviewer before the PR");
  4. Accept some, then Save;
  5. a follow-up that refers to the refused change.

  Read each turn step by step in the pane and on its draft page's Activity list.
- [ ] The same journey on **Claude** (`claude-opus-5-5`, with the workspace's API key).
- [ ] `findings.md` covers, per provider:
  - each turn's time, rounds, tokens and cost;
  - whether questions were answered without ops;
  - whether the follow-up respected the refused change;
  - what the Architect was told, checked against the pinned request.

  It also records the history caps measured against real token counts, and any gap the tests missed. Each such gap gets a lessons entry and a fix in this PR.
- [x] `CHANGELOG.md` entry under `[Unreleased]`.
- [ ] Update tech-stack where the build differed from group 1 (the build matched it, apart from the decision and change ids, which are as written there). Open the PR with the `open-pr` skill once the runs above are done.

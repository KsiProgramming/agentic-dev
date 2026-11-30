# Validation: Architect chat docked to the canvas, proposed ops shown as a diff

## Done when (from roadmap)

> AC-4 (second half)

AC-4 in full (`docs/product/product-spec.md` §12): "From a plain-language goal, the Architect returns a draft that validates; the user edits it in chat; changes show as a diff before applying." 9.4 proved the first half. This phase is done when, on the canvas of a workflow made from a draft:

1. A message asking for a change gives a proposal drawn as a diff on the canvas (Added, Changed and Moved cards, removed nodes listed) before anything is applied.
2. The person accepts all of it, some changes, or rejects it. Accepted ops are one unsaved edit, and Save stores them as a version that names the turns in its audit entry.
3. A question is answered with no proposal.
4. The next turn knows what was accepted and what was refused.

This is shown in real runs on Copilot and on Claude, read step by step.

## Automated checks

### Store (`packages/store/tests/test_architect_drafts.py`)

- [ ] Migration `0049`: every existing draft gets a thread, and an accepted draft's thread is bound to its workflow.
- [ ] Only one turn per thread is `queued` or `running`. Two concurrent `create_turn` calls: one wins, and the other raises `TurnInProgressError`.
- [ ] A decision is recorded once. Another workspace's thread and turns are not found.

### Tools and worker

- [ ] `test_architect_server.py`: `DraftBase(pending_ops=...)` is refused without `workflow_id`. `DraftSession.open` applies the pending ops, and ops that do not apply raise `PendingOpsError`.
- [ ] `test_architect.py`:
  - [ ] **`test_a_chat_turn_request_is_what_it_should_be`:** the node, the four draft tools, the instructions with the chat section, `<conversation>`, `<message>` and `<base-workflow>` in that order, the base with the pending ops applied, and the decisions in words.
  - [ ] **Caps:** an earlier answer is cut at 2,000 characters; there are at most 10 turns and 16,000 characters, with the note on what was left out.
  - [ ] **Escaping:** a message, an earlier answer or a rationale holding `</message>`, `</conversation>` or `</base-workflow>` cannot close its tag.
  - [ ] **`answered`:** a message turn that ends without a proposal but with a final text is `answered`; a goal draft in the same case is still `no_proposal`.
  - [ ] `test_no_request_contains_a_rationale` still passes.
- [ ] `test_architect_jobs.py`:
  - [ ] a turn runs on its thread's provider and Copilot connection;
  - [ ] a turn whose pending ops no longer apply ends `failed` with `base_not_found` and the provider is never called;
  - [ ] a turn's lease lapses and it starts again once, then `worker_lost`;
  - [ ] a cancelled turn ends `failed` with `cancelled`.

### API

- [ ] `test_architect_drafts.py` covers every new route and code: `message_empty`, `message_too_long`, `pending_ops_invalid`, `workflow_not_found`, `turn_in_progress`, `thread_other_workflow`, `decision_recorded`, `no_proposal`, `unknown_turn` on `PATCH`, and `404` for another workspace.
- [ ] `test_architect_roundtrip.py` runs a goal draft, then accept (the thread is bound), a message with pending ops, a decision, then `PATCH` with `architect_turns`. The `workflow.updated` audit entry names the turns.

### Web unit (`pnpm test`)

- [ ] `changes.test.ts`:
  - [ ] grouping for every change kind;
  - [ ] a `setParam` on an added node belongs to its Add;
  - [ ] dependencies are pulled in, and dependents dropped;
  - [ ] the original op order is kept;
  - [ ] a subset that does not apply returns the refusal;
  - [ ] the shared fixture `schemas/fixtures/architect/chat-proposal.json` groups into the three expected changes.
- [ ] `chat-pane.test.tsx`:
  - [ ] the loading, empty and error states;
  - [ ] the running line and Stop;
  - [ ] a question answered with no proposal block;
  - [ ] ticking and unticking with dependencies;
  - [ ] Accept selected disabled with its reason;
  - [ ] a decided block with no actions;
  - [ ] an answer holding `<script>` or an image shown as text.
- [ ] `builder.test.tsx`:
  - [ ] the preview marks Added, Changed and Moved cards;
  - [ ] edit menus are disabled while previewing, with the reason;
  - [ ] Accept is one undo step, and Reject leaves no edit;
  - [ ] a changed canvas re-checks the proposal;
  - [ ] Save sends `architect_turns` only for turns whose edits remain;
  - [ ] the rationale tooltip opens on keyboard focus;
  - [ ] `?architect=1` opens the pane.
- [ ] `status.test.ts`: `answered` reads Answered on the Succeeded badge.

### End to end, lint and CI

- [ ] `web/e2e/architect-chat.spec.ts` on the fake stack, in this order:
  1. goal, then Create workflow, then the canvas with the thread open;
  2. a question is answered;
  3. a change gives three changes and a marked preview;
  4. Accept selected (2 of 3), then Save; the version and the audit entry name the turn;
  5. a second proposal is rejected;
  6. an unsaved edit is part of the next turn's base.
- [ ] `a11y.spec.ts`: axe finds no serious issues on the canvas with the pane open and a proposal previewed, in light and dark.
- [ ] `layout.spec.ts`: screenshots of the same at 375, 768 and 1440 px, with no horizontal page scroll.
- [ ] `uv run ruff check`, `uv run ruff format --check`, `pyright`, `pnpm lint`, `pnpm typecheck` and prettier are clean. The OpenAPI client is regenerated and committed.
- [ ] CI is green, apart from the known red tests on main (memory: compare with main's CI before blaming the branch).

## Manual / demo checks

- [ ] **Local stack, fake Architect:** `docker compose up`, then open a workflow, `?architect=1`. At 375 and 1440 px, in light and dark:
  - [ ] the pane opens as tabs from 1024 px and as a sheet below;
  - [ ] the preview badges carry their icon and label and the `diff-added` edge;
  - [ ] the removed list uses the `−` marker;
  - [ ] every action works from the keyboard, including the change checkboxes and the rationale tooltip;
  - [ ] focus returns to the canvas after Accept and Reject.
- [ ] **Real run on Copilot:** a repo with a stored profile, then:
  1. a goal draft, then Create workflow;
  2. "why does it have N steps?" ends `answered` with no ops;
  3. "add a performance reviewer before the PR" gives a valid proposal whose added node carries a rationale;
  4. Accept some, then Save; the version's audit names the turn;
  5. a follow-up ("try the one I refused differently") shows, in its request (the draft's Activity) and in its answer, that it knew what was refused.

  Each turn is read step by step in the pane and on its draft page's Activity list.
- [ ] **Real run on Claude:** the same journey with `claude-opus-5-5`.
- [ ] **`findings.md`** in this folder covers, per provider:
  - each turn's time, rounds, tokens and cost;
  - whether questions were answered without ops;
  - whether the follow-up respected the refused change;
  - the history caps measured against the real token counts;
  - anything the tests missed, each with its lessons entry and fix.
- [ ] **Data as text:** a message holding Markdown links, raw HTML and an image tag is shown as text in the pane, and the Architect treats it as data. A rationale holding HTML shows as text in the tooltip.

## Merge criteria

- [ ] All checks above pass in CI, or the failure is on the known-red list and red on main too.
- [ ] Both real runs (Copilot and Claude) are done and written up in `findings.md`; lessons has an entry for each gap they found, with its fix in this PR.
- [ ] The specs are updated in the same PR:
  - [ ] tech-stack: the threads and chat contract, `PATCH`'s `architect_turns`, the "Architect chat (9.5)" UI section, and the decisions log;
  - [ ] design-language: the proposal diff on cards;
  - [ ] roadmap: the 9.5 row links this plan.
- [ ] `CHANGELOG.md` has an entry under `[Unreleased]`.
- [ ] No secret, token or connection id appears in a turn's events, the request fixtures or `findings.md`. Real-run JSONL stays outside the repo.
- [ ] Any CLAUDE.md UI rule broken is named in the PR and recorded in tech-stack.

# Architect chat docked to the canvas, proposed ops shown as a diff

Roadmap phase: 9.5
Branch: plan/9.5-architect-chat-canvas-diff

## Context

9.4 (#280) made the Flow Architect a product feature. A person describes a goal, a queued worker job drafts a workflow through `propose_ops` (9.3), and the person reads each node with its rationale and accepts the draft as a workflow. That is AC-4's first half. The second half is still missing: "the user edits it in chat; changes show as a diff before applying" (`docs/product/product-spec.md` §12, AC-4; §9.3 "Architect chat"). Today, once a draft becomes a workflow, the only way to change it is the canvas. Asking the Architect for a change means a new draft and a new page, and nothing shows what the change would do before it is accepted.

This phase docks a chat to the builder canvas (`/workflows/{id}`):

- A person writes "add a performance reviewer before the PR" or "why 6 workers?".
- The Architect answers in a short message and, when the message asks for a change, proposes graph operations.
- The canvas draws those ops as a diff on the workflow as it stands, unsaved edits included.
- The person accepts all of it, accepts some changes, or rejects it. Accepted ops become an ordinary unsaved edit, which Undo removes and Save stores as a version.

It depends on 9.1–9.4 (done), 5.2 (canvas edits and Save), 5.6 (live validation), 5.7 (`diffSpecs` and `DiffBadge`) and 8.3 (provider selection and personal Copilot connections). It completes AC-4. It unblocks:

- 9.6, which adds an estimate to each proposal;
- 9.7 (Manual mode: "Architect only validates and suggests");
- 9.8, whose runtime proposal cards reuse this diff view (product spec §9.4);
- 9.9 and 9.10, which learn from what people accepted and rejected.

Principles and choices that drive it:

- **1, One spec:** the chat changes a workflow only through graph operations, and accepted ops go through the builder's own edit stack, `applyOps` check and `PATCH`. There is no second save path. The diff is 5.7's `diffSpecs`, not a new one.
- **2, Safe by construction:** the platform enforces three things, never the model. Rounds are counted (`MAX_ROUNDS`). One turn runs at a time per thread. A subset of changes must apply in the browser before it can be accepted.
- **3, Humans approve:** nothing the Architect proposes reaches the workflow until a person accepts it, and nothing is stored as a version until a person saves.
- **5, Data, never instructions:** the person's message, the conversation history, the base workflow (with its rationales) and the repo profile reach the Architect between tags, as data. The Architect's answer and each rationale are rendered as sanitised Markdown or text (CLAUDE.md rule 11).
- **6, Transparency:** every turn is a stored draft with its events, rounds and cost. The decision on each proposal is recorded, and a version saved with accepted ops names the turns it came from in its audit entry.
- **lessons 1, 16 and 17:** this phase changes what the Architect receives (history, a message, unsaved edits). So the request is pinned by a test, and the phase is done only after real runs on Copilot and on Claude have been read step by step.

## Scope

### In scope

- **Threads.** A conversation with the Architect is a **thread**, and each turn in it is a 9.4 draft. A turn reuses the draft's queue, lease, recovery, cancel, events, rounds and cost, so no second job type exists.
  - **The `architect_threads` table:** workspace, `workflow_id` (unset until the thread is bound to a workflow), repo, provider, model, Copilot connection, `created_at`.
  - **New columns on `architect_drafts`:**
    - `thread_id`;
    - `kind`: `goal` for a 9.4 draft, `message` for a chat turn; the person's text stays in `goal`;
    - `pending_ops`: the unsaved edits the turn's base included;
    - `decision` with `decided_at`.
  - **Migration:** it gives every existing draft a thread of its own. An accepted draft's thread is bound to the workflow it became.
  - **Binding:** a thread is bound to a workflow when its goal draft is accepted (9.4's accept) or when its first turn starts from a stored workflow.
- **Turns build on the canvas as it stands.** A turn's base is `{workflow_id, base_version, pending_ops}`: the version shown on the canvas plus its unsaved edits, sent as ops. `DraftBase` gains `pending_ops`, and `DraftSession.open` applies them with `apply_graph_ops`. A batch that does not apply is refused before any model call (`422 pending_ops_invalid`). The Architect's ops apply on top of that base, as 9.3's always do.
- **A chat turn may only answer.** A `message` turn that ends without calling `propose_ops` but with a final text gets the new status `answered`, not `no_proposal`. The instructions say: answer a question without proposing ops, and propose ops only when the message asks for a change. A goal draft with no proposal stays `no_proposal`.
- **What the Architect receives in a turn** (`architect_turn_request`):
  - **Instructions:** `ARCHITECT_INSTRUCTIONS` plus a chat section. Change only what the message asks for. Keep the person's nodes and edits. Give every node you add a rationale. Answer questions in a short plain-text reply.
  - **Input**, in this order, each between its tags with `<` escaped:
    1. `<conversation>`: the earlier turns of the thread, oldest first. For each turn: the person's goal or message; the Architect's final text, cut at 2,000 characters; how many ops it proposed; and the decision ("accepted 2 of 3 changes: add `perf_review`, change `pr`; rejected: remove `lint`", or "not decided"). It keeps the last 10 turns, cut at 16,000 characters in total, oldest dropped first, with a note saying how many were left out.
    2. `<message>`: the new message.
    3. `<base-workflow>`: the spec with the unsaved edits applied.
  - **Not included:** the canvas's unsaved state outside the spec (the selection, the compare view) is never sent.
  - **Pinned:** `test_a_chat_turn_request_is_what_it_should_be` checks the node, the tools, the instructions, each tag, the caps and the escaping.
- **API** (`agentic_api.architect`, scoped to the workspace like 9.4's routes):
  - **`POST /architect/drafts`:** `base` gains `pending_ops` (with `workflow_id` only), and the draft gets a new thread.
  - **`POST /architect/drafts/{id}/messages {message, base: {workflow_id, base_version, pending_ops?}}`:** `202` with the queued turn, added to `{id}`'s thread with its provider, model, connection and repo.
    - `422`: `message_empty`, `message_too_long` (over 4,000 characters), `workflow_not_found`, `pending_ops_invalid`.
    - `409`: `turn_in_progress` (the thread's last turn is `queued` or `running`) and `thread_other_workflow` (the thread is bound to another workflow).
  - **`GET /architect/threads?workflow_id=`:** the workflow's threads, newest first, as compact rows.
  - **`GET /architect/threads/{id}`:** the thread and its turns in order, each a `DraftView` with `kind`, `pending_ops` and `decision`.
  - **`POST /architect/threads {workflow_id, repo, provider?, model?, copilot_connection_id?, message, base}`:** starts a thread from the canvas ("New conversation", or a workflow with none). The provider is chosen and checked as in 9.4's `POST`.
  - **`POST /architect/drafts/{id}/decision {outcome: "accepted" | "partial" | "rejected", changes: [...]}`:** `204`. It records which changes were taken and which were refused (the change ids of "Accept some", below).
    - It is only for a finished turn with ops.
    - It can be recorded once: `409 decision_recorded`, or `409 no_proposal` for a turn with no ops.
  - **`PATCH /workflows/{id}`:** takes an optional `architect_turns: [draft ids]`, kept in the `workflow.updated` audit details and checked to be turns of this workspace (`422 unknown_turn` otherwise).
- **Changes: the unit of "Accept some"** (`@/architect/changes`, pure functions with tests). A proposal's ops are grouped into **changes** by the node each one is about:
  - **Add `x`:** an `addNode` with the nodes inside it, the `connect` that places a detached `x`, and every `setParam` on `x` or on a node inside it.
  - **Change `x`:** the `setParam`s on an existing node, or on the document when there is no node.
  - **Remove `x`:** a `removeNode`.
  - **Move `x`:** a `connect` or `disconnect` of an existing node.
  - **Wrap `a`…`c` in `x`:** a `wrap`.

  A change **depends on** another when one of its ops names a node that the other adds (`at.after`, `at.parent`, `connect`'s `from` or `to`, `wrap`'s `node_ids`).

  - **Ticking and unticking:** ticking a change ticks what it depends on ("also adds `perf_review`"), and unticking one unticks what depends on it.
  - **What is accepted:** the chosen changes' ops in their original order. They must apply with `applyOps` on the canvas's current spec, or Accept is disabled with the op's refusal as the reason.
  - **Change ids:** a change's id is stable (its kind and node id). It is what the decision records.
- **The chat pane, docked to the canvas** (`@/architect/chat-pane`):
  - **Placement:**
    - From 1024 px, one right-hand pane with underline tabs "Architect" and "Step" (the 5.4 side panel). Selecting a node opens "Step"; "Ask the Architect" (a sparkles button in the header) opens "Architect".
    - Below 1024 px, it is a sheet from the right.
    - `?architect=1` opens it.
  - **The thread** is shown as a list of turns:
    - the person's message;
    - while a turn runs, its status ("Drafting", ticking `Duration`) and its latest activity as one line ("Reading the repo profile…", from its events), with Stop;
    - then the Architect's answer as sanitised Markdown (`AgentMessage`), the rounds and its cost (`Money`);
    - a proposal block, when it has ops.
  - **The proposal block:**
    - **Change list:** each change with a checkbox, its kind and node id (mono) and the added node's rationale as text. "Also adds …" appears under a change that pulls in a dependency. Hovering or focusing a change highlights its card.
    - **Issues:** the issues still open if the proposal ended `invalid`, or the op that did not apply, in which case there is no diff and nothing to accept.
    - **Actions:** Accept all, Accept selected (N), Reject. Once decided, the block reads "Accepted 2 of 3 changes" or "Rejected", with no actions.
  - **The composer:** a textarea counting up to 4,000 characters. Enter sends and Shift+Enter starts a new line. It is disabled while a turn runs.
    - On a workflow with no thread, the first message asks for the repo (the repo combobox, with a mono `owner/name` field without GitHub) and the provider (`ProviderChoice`).
    - "New conversation" starts a fresh thread.
  - **States:** `LoadingState`, `EmptyState` ("Ask the Architect to change this workflow or explain it.", with the composer as its action) and `ErrorState` with Retry. The pane polls every 2 s while a turn is queued or running, as the draft page does.
- **The diff on the canvas.** While a proposal is undecided and its tab is open, the canvas draws the proposal as a preview: the current spec, unsaved edits included, with the chosen changes applied. The preview redraws as changes are ticked.
  - **Marking:** cards are marked with 5.7's `DiffBadge` (Added, Changed, Moved). An added card also gets a `diff-added` edge. Removed nodes are listed in the change summary with the `−` marker in `diff-removed`, not drawn in place. A changed node's side panel shows "Changed by the proposal" with each parameter before and after, as 5.7's "Changed since version m" does.
  - **Locked while previewing:** the canvas is read-only, its edit menus disabled with "Accept or reject the Architect's proposal first."
  - **Accepting:** Accept adds the chosen ops as **one** edit labelled "Architect: <first line of the message>" (one Undo step), records the decision, and leaves the canvas editable with the usual "N unsaved changes" and live validation.
  - **Saving:** Save sends `architect_turns` with the turns whose ops are still among the edits.
  - **Rejecting** records the decision and drops the preview.
  - **The canvas changed meanwhile:** if the person edited the canvas after sending, the proposal is checked against the current spec. If it still applies, it is shown. If not, the block says "The workflow changed since you asked; ask again" and offers only Reject.
- **Continuing the draft's thread.** 9.4's "Create workflow" and "Open workflow" go to `/workflows/{id}?architect=1`. The pane opens on that draft's thread: its goal, its answer, and its proposal shown as decided ("Accepted as version 2"). A following message carries the conversation on.
- **Rationale on the canvas cards.** A card whose node has a `rationale` shows it in a tooltip on an info icon beside the card's name. The tooltip opens on hover and on keyboard focus, and the icon has an `aria-label` ("Why this step"). The icon is a tab stop on the builder and in the preview, and shows the rationale as text. The run map's cards are unchanged.
- **The stack's fake Architect** (`fake_scripts.py`) answers chat turns for e2e:
  - a message ending in "?" is answered with no ops;
  - any other message is answered with a canned proposal of three changes: add a reviewer with a rationale, change an existing node's instructions, and add a node that depends on the reviewer.
- **Real runs:** the AC-4 journey on the canvas, once on Copilot and once on Claude, read step by step in the pane and on each turn's draft page. The results go in `findings.md` in this folder.
- **Specs:**
  - tech-stack: "Architect drafts (API contract)" gains threads, turns, `answered`, `pending_ops`, decisions and the endpoints above; the UI design system gains "Architect chat (9.5)" (the pane, the proposal block, the preview, the rationale tooltip); "Workflows and graph operations" gains `PATCH`'s `architect_turns`; decisions log rows.
  - design-language: the `diff-added` edge on a proposed card, and the removed list's marker.
  - roadmap: the 9.5 row links this plan.
  - `CHANGELOG.md`: an entry.
  - lessons: an entry if a real run shows what the tests missed.

### Out of scope

- **Chat on the draft page before a new-base draft is accepted.** The chat lives on the canvas. A draft still becomes a workflow through 9.4's Create workflow, and the conversation goes on there.
- **Removed nodes drawn in place.** Not chosen. They are listed in the change summary instead.
- **Editing a proposed op before accepting it.** Accept, then edit on the canvas as usual.
- **Streaming the Architect's text while it types.** The pane polls and shows the latest activity line. SSE for drafts stays out, as in 9.4.
- **The cost and time estimate on a proposal:** 9.6.
- **Manual and Autonomous modes:** 9.7. Turns are Assisted, like 9.4's drafts.
- **Runtime proposal cards in the monitor:** 9.8, which reuses the proposal block and preview.
- **Learning from decisions and the evaluation set:** 9.9 and 9.10. This phase records the decisions they will read.
- **A budget for chat turns.** Their cost is recorded and shown, and no cap applies (mission: budget is optional).
- **Showing rationale on the run map's cards and in the run console.**
- **Browsing old threads beyond the latest.** "New conversation" starts a fresh one, and older threads stay reachable from their drafts in the Drafts list.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| What a chat turn is | A 9.4 draft (`kind: message`) in a thread; a new `architect_threads` table holds the workflow, repo and provider | Reuses the queue, lease, recovery, cancel, events, rounds and cost as they are (principle 9), and the product spec's `POST /architect/drafts/{id}/messages` shape. A separate turn table would copy all of it. |
| A turn's base | The version shown plus the canvas's unsaved edits, sent as `pending_ops` and applied before the model is called | The user's choice: canvas edits and chat mix freely, with no "Save first". The ops stay graph operations on a stored version (principle 1). |
| A question with no change | Status `answered` for a message turn with a final text and no proposal | "Why 6 workers?" is a success, not a failed draft (`no_proposal` reads "No draft", Failed). It keeps 9.10's numbers honest. |
| Granularity of "Accept some" | Changes grouped by the node they are about, with dependencies pulled in, checked by `applyOps` before Accept | Single ops are too fine (a `setParam` on a node that was not added cannot apply). Whole proposals are too coarse for AC-4's "accept some". |
| Where accepted ops go | One unsaved edit in the builder (one Undo step), saved by `PATCH` like any edit | Principle 1: one save path, one undo, one version history. Accept never writes a version on its own (principle 3). |
| Recording decisions | `POST .../decision` per turn, told to the next turn and kept for 9.9 and 9.10; `PATCH` carries `architect_turns` into the audit | The Architect must know what was refused, or it proposes it again. Principle 6: a version says which proposals it holds. |
| How the diff looks | 5.7's `diffSpecs` and `DiffBadge` on the proposal preview, a `diff-added` edge on added cards, removed nodes listed with a `diff-removed` marker | One diff model for Compare and the chat. The diff hues are for changes, never status (design-language); the badge's icon and label carry the meaning, not colour alone. |
| Where the chat docks | One right-hand pane with "Architect" and "Step" tabs from 1024 px, a sheet below | The builder has one right-hand slot (the side panel). Two panes would squeeze the canvas at 1024 px. |
| Continuing a draft | Create and Open workflow land on the canvas with the draft's thread open | The user's choice. The goal and the first answer are the context of every later turn. |
| Rationale on cards | A tooltip on an info icon that opens on hover and on focus | The product spec asks for "on hover". The focusable icon keeps it reachable by keyboard (CLAUDE.md rule 10). |
| Order of work | Contract and backend first, then the browser's change logic, then the pane and diff, then the real runs | The user's choice. The request the Architect receives is pinned before any UI is built on it. |
| Real runs | Copilot and Claude | The user's choice. The chat changes what the Architect receives on both providers (lessons 1). 9.3 and 9.4 ran Copilot only. |

## Open questions

- **How long a chat turn takes.** The mission's 60 s target is for a first draft. The real runs measure a turn's time on both providers. If a typical change takes far longer, `findings.md` says so, and the roadmap gets a follow-up rather than a silent change.
- **Whether Copilot answers a question without calling a tool.** 9.3's Copilot runs always called `propose_ops`. If the real run shows the Architect proposing ops for a question, the instructions change and lessons gets an entry.
- **Whether the history caps (10 turns, 16,000 characters) are right.** They are set from 9.4's draft sizes and checked against the real runs' token counts.

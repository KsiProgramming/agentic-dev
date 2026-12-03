# Manual and Autonomous modes

Roadmap phase: 9.7
Branch: plan/9.7-manual-autonomous-modes

## Context

9.1 to 9.6 (#277 to #282) built the Flow Architect in **Assisted** mode only. The Architect drafts a workflow, and nothing is stored or run until a person accepts it. `POST /architect/drafts` takes `mode`, but its only value is `assisted` (tech-stack → "Not in 9.4"). The product spec (`docs/product/product-spec.md` §5.1) has three modes:

| Mode | Who designs | When the flow runs |
|---|---|---|
| Manual | The person, on the canvas; the Architect only validates and suggests | When the person presses Run |
| Assisted | The Architect drafts; the person edits | After the person approves the draft |
| Autonomous | The Architect drafts and starts the run | At once; gates still apply to writes |

The roadmap's "Done when": **an Autonomous run starts immediately and still stops at write gates.**

Write gates already hold, because the one validator (`check_ops`, `validate_workflow`) refuses an ungated write: `publish_gate_issues`, `create_repo_issues` and `jira_write_issues`. A draft that would push, open a PR, create a repo or write to Jira without a gate is never `valid`, so it never runs. This phase adds three things:

- **The hand-off.** A valid Autonomous draft becomes a workflow and a queued run, with no person in between.
- **Guardrails.** They decide when the platform may skip the draft review.
- **Manual mode** in the canvas chat.

It depends on:

- 9.4 and 9.5: drafts, threads, accept.
- 9.6: `based_on` and the estimate, which 9.6 left for 9.7 to use ("9.7 decides how Autonomous mode uses the estimate").
- 3.3: a budget is a hard stop.
- 12.1: Postgres is the queue's source of truth.
- 8.3: provider resolution.

It unblocks:

- 9.8: structural changes at runtime "need approval except in Autonomous mode".
- 9.9: a promoted flow becomes a template that Autonomous can run.

Principles and choices that drive it:

- **Mission v1 decision, "Autonomous mode is allowed for code-writing workflows":** it skips draft approval, never a write gate. Nothing in this phase can approve, skip or shorten a gate. The run waits in the Inbox like any other.
- **Principle 2, open but safe by construction:**
  - the platform decides whether to start the run, never the model;
  - the decision is read from the session and the estimate, never from the model's text (as in 9.3);
  - an Autonomous run always has a budget, as its hard stop.
- **Principle 3, humans approve irreversible actions:** Autonomous never edits a stored workflow. It only creates a new one, so it cannot change a flow a person approved.
- **Principle 5, data not instructions:** the goal becomes the run's input as data, the same way a person's input does.
- **Principle 6, transparency:** the run says the Architect started it and links to the draft. A draft that did not start its run says why.
- **Principle 8, truthful numbers:** the budget check uses 9.6's estimate. When the estimate is a lower bound (`unpriced_nodes`), it is not trusted against a budget.
- **Lessons 1, 16 and 17:** Manual mode changes what the Architect receives (no `propose_ops`, new instructions). So the request is pinned by a test, and the phase is done only after a real run has been read step by step. That real run uses Copilot (the user's rule for real runs).

## Scope

### In scope

- **`mode` on drafts and threads:** `manual`, `assisted` (the default) or `autonomous`.
  - `architect_drafts.mode` already exists; its check gains the two new values.
  - `architect_threads` gains `mode`. A turn takes its thread's mode.
  - Alembic `0050_architect_modes`.
- **Autonomous on `POST /architect/drafts`** (`mode: "autonomous"`, optional `budget_usd`). It is refused with `422` (`{code, message}`) when:
  - `autonomous_disabled`: the workspace has not allowed it (see the switch below);
  - `autonomous_needs_new_base`: the base is a stored workflow. Autonomous never edits one;
  - `autonomous_needs_budget`: neither the request nor the workspace sets a budget.

  Threads and chat turns (`POST /architect/threads`, `.../messages`) refuse `autonomous` with the same `422 autonomous_disabled` code: a chat edits a person's workflow.
- **The hand-off** (worker). When an Autonomous draft ends `valid`, the worker checks the guardrails. If they all pass, **one transaction** does three things:
  - accepts the draft, as `accept_draft` does for a new base: version 1 from the template, version 2 from the ops;
  - inserts the queued run of that version with `create_run_in` (run creation pulled out of `create_run` so it can share the transaction);
  - writes `draft.run_id`.

  After the commit the run's id is pushed on `runs:queue`. If that push is lost, 12.1's sweep queues the run again. The run:
  - has `trigger: "architect"` and `runs.architect_draft_id`;
  - takes the draft's repo (default branch), provider, model and Copilot connection. The person who asked for the draft is its starter (8.2), so it is not a "triggered run kept on Claude";
  - takes the goal as its text input;
  - has the budget as its hard stop.

  A retried or recovered hand-off never starts a second run: `run_id` is set once, under the draft's row lock.
- **Guardrails.** A valid Autonomous draft starts its run only when every guardrail passes:
  1. It is **based on a template** (9.6's `based_on`), "repeated jobs with a proven template".
  2. Its **estimate is fully priced**: an estimate exists and has no `unpriced_nodes`.
  3. The estimate's **high end fits the budget**: the request's `budget_usd`, else the workspace's.
  4. The workflow **needs no input it cannot be given**: its `input.kind` is not `jira_issue` or `spec_file`.
  5. **`create_run_in` accepts it**: no `PolicyViolationError` and no `ProviderGapError`.

  Otherwise the draft stays `valid` and unaccepted, like an Assisted draft. Its `launch` records `{started: false, reason}`, with `reason` one of `not_from_template`, `unpriced`, `over_budget`, `needs_input` or `run_refused`, and the page says it as a sentence. A draft that ends `invalid`, `no_proposal` or `failed`, or is cancelled, starts nothing.
- **Workspace switch.** The workspace policy gains `allow_autonomous` (off by default). It is shown as a switch on Settings › Limits and budgets ("Let the Architect start runs on its own"), with one line saying write gates still apply. Saving it writes the policy's usual audit entry.
- **Manual mode in the canvas chat.** A `manual` thread's turns:
  - get every architect tool except `propose_ops`, including `validate`, which they use on the base;
  - get `MANUAL_INSTRUCTIONS`: review the workflow as it stands, report what `validate` finds, suggest changes in plain text, and never say a change was made;
  - always end `answered`, so the canvas never shows a proposal block.

  `architect_manual_request` is pinned by a test, as `architect_turn_request` is.
- **API views.**
  - `DraftView` gains `mode`, `budget_usd`, `launch` and `run`: `{id}` once started.
  - `ThreadRow` and `ThreadView` gain `mode`.
  - Run summaries gain `trigger: "architect"` with `architect_draft_id`.
  - `GET /runs` lists Autonomous runs like the others.
- **Web.**
  - **Goal sheet:** a segmented mode choice:
    - **Draft for review** (Assisted, the default);
    - **Draft and run** (Autonomous): shown only when the workspace allows it and the base is "New workflow". It has a budget field, prefilled with the workspace's budget and required, and one line: "The Architect starts the run if the draft is valid. Pushes and pull requests still wait for your approval.";
    - **Build it yourself** (Manual): creates the blank workflow and opens `/workflows/{id}?architect=1` with a Manual thread, the goal put in the composer but not sent.
  - **Draft page:**
    - the mode in the header's metadata;
    - once started, "Started run <IdChip>" and an **Open run** action;
    - when not started, the reason as a sentence above **Create workflow**.
  - **Chat pane:** "New conversation" picks **Suggest only** (Manual) or **Propose changes** (Assisted). The thread's mode is shown in the pane's header.
  - **Run console and runs list:** the trigger reads "Architect · draft <id8>", linking to the draft. It is grey text, not a coloured pill (rules 2 and 3).
- **Fake Architect** (`fake_scripts.py`): an Autonomous goal draft that proposes from `generate-docs`, so e2e reaches the started run and its PR gate.
- **Specs:**
  - tech-stack:
    - "Architect drafts": `mode`, the hand-off, guardrails, `launch`, the refusals;
    - "Threads and chat turns": the thread's mode and Manual turns;
    - run summaries: `trigger: architect`;
    - "UI design system → Architect drafts / chat": the screens;
    - "Settings": the switch;
    - decisions log rows.
  - mission: the v1 decision on Autonomous gains "only from a template, within a budget, when the workspace allows it".
  - roadmap: the 9.7 row links this plan.
  - `CHANGELOG.md`: an entry.
  - lessons: an entry if the real run shows what tests missed.

### Out of scope

- **Autonomous on a stored workflow, or from a chat turn.** It would change a flow a person approved. Refused.
- **"Create and run" on a valid draft that did not start.** The person creates the workflow and runs it as today.
- **Runtime adaptation and its approvals** (9.8), even in Autonomous mode.
- **Promoting stored workflows to templates** (9.9). Until then Autonomous runs only the code templates.
- **Autonomous for Jira- or webhook-triggered goals.** A goal comes from a person on the goal sheet or the API. Triage on intake is 18.3.
- **Earned autonomy, auto-approving any gate.** Parked in `ideas.md`; it needs a mission change.
- **Manual mode's Architect commenting on the canvas unasked** (live suggestions as the graph changes). Manual is a chat the person opens.
- **A budget for the draft itself.** It costs cents, as in 9.4.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the hand-off runs | In the worker, when `process_draft` ends a draft `valid`: accept and insert the queued run in one transaction, then enqueue; 12.1's sweep covers a lost push | The user's choice. There is no request to hang it on, and the worker owns the draft's lease. One transaction means a draft is never accepted without its run, or the reverse. A separate launch sweep would add a second moving part and a delay. |
| Autonomous base | New workflows only | Principle 3 and the user's scope: it never changes a workflow a person approved. |
| Template only | A valid draft starts its run only when `based_on` is set | The user's choice, following the product spec: "repeated jobs with a proven template". Nobody has seen a flow built from primitives run. |
| Budget | Required (request, else workspace), else `422 autonomous_needs_budget`; the run gets it as its hard stop; the estimate's high end must fit it | The user's choice. Runs outside Autonomous stay uncapped (mission v1). Autonomous removes the person who would look at the cost, so a cap stands in for them. |
| An unpriced estimate | Never starts the run (`unpriced`) | A lower bound compared with a budget would look safe when it is not (principle 8). A template with past Copilot runs is priced from its baselines (9.6). |
| Workspace switch | `allow_autonomous` in the workspace policy, off by default | The user's choice. An admin decides whether the draft review may be skipped (mission persona: platform admin). |
| A guardrail that fails | The draft stays `valid` and unaccepted with `launch.reason`; it falls back to Assisted | Nothing is lost (principle 9). The person can still create the workflow, and sees why it did not start. |
| The run's trigger | New value `architect`, with `architect_draft_id` | "What started the run" must be true (principle 6). `api` or `manual` would hide that no person reviewed the flow. |
| The run's provider | The draft's provider and connection; the draft's asker is the starter | A person asked for it on the goal sheet. That is not a webhook run, which 8.1 keeps on Claude. |
| Manual mode | A thread mode whose turns have no `propose_ops`; the canvas shows no proposal | The user's choice. "The Architect only validates and suggests" (§5.1), built from 9.5's thread with one tool removed. |
| Order of work | Contract and migration, store, worker hand-off, API, Manual, web, real run | The user's choice: contract first, the risky hand-off before any screen. |
| Validation | Store, worker and API tests; web checks and e2e; a real Copilot run | The user's choice. Manual's request test is kept, because lessons 1 asks for it when what agents receive changes. |

## Open questions

- **Past Copilot runs for the real run.** The real run uses Copilot. A template with no past Copilot runs in the workspace has an unpriced estimate, so it falls back to review. The real run first runs Generate docs once by hand, so that it has baselines. If baselines from one run do not price every node, `findings.md` says so, and the guardrail is revisited before merge.
- **The goal as the run's input.** Generate docs and Audit take a text input. If the real run shows a template that reads the goal badly as its input, the instructions ask the Architect to set the template's parameters instead, and lessons gets an entry.

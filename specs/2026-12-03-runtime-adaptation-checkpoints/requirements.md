# Runtime adaptation at checkpoints

Roadmap phase: 9.8
Branch: plan/9.8-runtime-adaptation-checkpoints

## Context

9.1 to 9.7 (#277 to #283) built the Flow Architect before a run: it drafts a workflow, a person reads it in chat, and in Autonomous mode it starts the run. Once the run starts, the Architect plays no part. When a step fails, the run fails. When a reviewer keeps sending work back, the loop uses up its passes. When a hub plans more than anyone expected, the tasks run anyway.

The product spec (`docs/product/product-spec.md` §5.3 step 8) closes that gap:

> At checkpoints (a node fails, a hub's plan differs from the estimate, a reviewer rejects twice), the Architect may propose operations. Parameter tweaks inside policy apply automatically; structural changes need approval except in Autonomous mode.

§9.4 adds: "Runtime change proposals from the Architect appear as cards with the same diff view as the chat."

The roadmap's "Done when": **proposal cards appear in the monitor.**

It depends on:

- 9.3 to 9.5: `propose_ops`, the repair loop, draft rows and events, the proposal block and its diff;
- 9.6: the estimate;
- 9.7: Autonomous runs (`trigger: architect`, `architect_draft_id`);
- 13.7: the breaker pause, the pattern for "pause, a person decides, resume from the checkpoint";
- 12.4: setParam on a step whose checkpoint stays valid;
- 3.2 and 3.3: frozen policy, a budget as a hard stop.

It unblocks:

- 9.9: Learn stores the final graph and its edits, and runtime revisions are some of them;
- 9.10: the adaptation outcome is one more metric.

Principles and choices that drive it:

- **Principle 1, one spec, many views.** A runtime change is a batch of graph operations applied to the run's spec. It is stored as a new **revision of the run's spec**, never as a hidden patch. The run map draws the current revision. The original spec and every revision stay readable.
- **Principle 2, open but safe by construction.** The platform decides whether a change is a parameter tweak, never the model. Every revision goes through the same validator and the run's frozen policy. A cap on adaptations per run means a run cannot loop on the Architect.
- **Principle 3, humans approve irreversible actions.** No adaptation approves, skips or shortens a write gate. The one validator refuses an ungated write in a revision exactly as it does in a draft (9.7). Autonomous mode skips the approval of a structural change, never a gate.
- **Principle 5, data not instructions.** The error, the step's answer, a reviewer's feedback and a hub's plan are model or repo output. They reach the Architect between tags as data, `<` escaped.
- **Principle 6, transparency.** Every checkpoint, proposal, decision and revision is an event. The Architect's own activity is kept as a draft's events (9.4). Its cost counts in the run.
- **Principle 8, truthful numbers.** Time spent waiting for a decision on a proposal is waiting time, never active time.
- **Mission v1 decision, "Budget is optional".** An adaptation never runs once the budget is spent. Its cost counts toward the budget like any step.
- **Lessons 1, 13, 16, 17 and 18.**
  - The Architect's adaptation request is pinned by a test, and the phase is done only after a real run (Copilot) has been read step by step.
  - A loop checkpoint must leave a pass to act on (13).
  - The instructions say when to use each tool (16) and carry `OPS_REFERENCE` (17).
  - A rejected proposal is told to the Architect with what it meant (18).

## Scope

### In scope

- **Turning it on.** It is opt-in and off by default.
  - The workspace policy gains `adapt_runs` (default `false`) and `max_adaptations` (default 2, range 0 to 5).
  - A workflow spec may set `adapt: {enabled?, checkpoints?}`, which overrides the workspace either way and may narrow the checkpoints.
  - Both are resolved and frozen on the run when it is created (`runs.policy`), so a run that is already going never changes behaviour.
  - With adaptation off, every run behaves exactly as today: no new event, no new wait.
- **Three checkpoints**, each detected by the engine, never by a model:
  - `step_failed`: a top-level step (12.4's steps; a container is one step) ends `node_failed`. A policy stop (limits, budget), a cancel, an expiry and a breaker pause are never checkpoints: they are clean stops (AC-7) or decisions of their own.
  - `reviewer_rejected`: a loop ends its second pass in a row with `until` false (a reviewer's `changes`, an evidence send-back) and still has a pass left (lesson 13). It is checked once per loop per run, at the boundary before the next pass.
  - `plan_off_estimate`: an orchestrator's `plan_made` (first plan or replan) trips either of these, checked before any task starts:
    - with a budget, the plan's projected cost is over the budget: what has been spent, plus its tasks priced by 9.6's estimator, plus the estimate's middle for the steps left;
    - with at least 5 past completed runs of the workflow, the plan has more than twice the node's mean task count (`plan_baselines`, frozen on the run like 13.7's `cost_baselines`).
- **A checkpoint pauses the run where it can resume.** The engine compiles an interrupt point at each place:
  - for `step_failed`, the checkpoint before the failed step, as a breaker pause leaves it;
  - for `reviewer_rejected`, the loop's pass boundary;
  - for `plan_off_estimate`, between the hub's plan and the first task.

  The engine writes `checkpoint_reached` and ends the attempt `waiting`.
- **The Architect proposes.** In the same attempt, holding the lease, the worker runs one adaptation:
  - It is a 9.4 draft row with `kind: "adaptation"` that names the run and the checkpoint, so its rounds, events, cost and cancel come for free.
  - It runs on the run's default provider, on Opus when that provider is Claude.
  - It has the draft tools without `search_templates` and `from_template`. Its `propose_ops` runs in an `AdaptSession`:
    - ops apply to the run's current revision;
    - only **open** nodes may change: nodes not started yet, plus the node that will run again (the failed step, the loop's body, the orchestrator at its plan). Any other node is a frozen-node issue (`adapt_frozen`) that the Architect repairs within its 3 rounds;
    - every added node needs a rationale.
- **The platform classifies the change** (`classify_ops`). A **parameter tweak** is a batch of `setParam` ops only, each on an existing open node, each path in `AUTO_PARAMS`:
  - `instructions`, `role`, `rationale`;
  - `model` (the same provider, priced under a budget);
  - a loop's `max_iterations`, and a map's or orchestrator's `max_concurrency` and `max_workers`, each within policy;
  - a tool node's `timeout_s`.

  Anything else is **structural**: added, removed or moved nodes, wraps, `tools`, `provider`, `paths`, breakers, and any change to a gate or a publisher.
- **How each class applies.**
  - A valid parameter tweak applies on its own: a new revision, `spec_adapted` with `source: "auto"`, and the run is queued again.
  - A valid structural change applies on its own in an **Autonomous run** (`trigger: architect` from a draft whose `mode` is `autonomous`), with `source: "autonomous"`, but only when the revision's estimate fits the budget that is left. Otherwise it waits.
  - Anything else waits for a person. The run is `waiting` with `waiting_gate.adaptation`, it counts in "Needs approval" and the Inbox, and the approval's TTL applies (11.3).
- **The decision.** `POST /runs/{id}/approvals` on the checkpoint's node:
  - **Approve** takes all the changes, or a chosen subset by op indices, as 9.5's accept some. The server checks the chosen ops again on the current revision and refuses ones that no longer apply with `409 adaptation_no_longer_valid`.
  - **Reject** keeps the spec: a `step_failed` run then fails as it would have; a loop takes its next pass; the orchestrator runs its plan.
  - **Expiry** cancels the run, as every expired approval does (11.3).
- **In-place resume.** The worker resumes the run on the latest revision: it compiles it and goes on from the paused checkpoint, never from a new run.
  - Completed nodes are not run again.
  - The failed step runs again from its start.
  - An orchestrator whose own parameters changed drops its plan and asks its hub again (`plan_dropped`); one that did not change keeps its plan.
  - A spike comes first (plan group 1) and records in `findings.md` which op kinds resume safely in place. A kind that cannot is refused by the `AdaptSession` as `not_in_place`, so the Architect never proposes it.
- **No proposal.** A proposal that is not valid after 3 rounds, an Architect that proposes nothing, a provider failure, the cap of adaptations reached or no budget left: each writes `checkpoint_skipped` (a fixed reason), and the run goes on as if adaptation were off.
- **Store** (Alembic `0051_runtime_adaptation`):
  - `run_spec_revisions`: append-only, with `revision`, `spec`, `ops`, `base_revision`, `adaptation_id`, `source` and `created_at`;
  - `runs.spec_revision` and `runs.adaptations` (a count);
  - `runs.plan_baselines`;
  - `architect_drafts`: `kind` gains `adaptation`, plus `run_id_adapted` and `checkpoint` (JSONB);
  - `workspace_policies`: `adapt_runs` and `max_adaptations`.
- **Events:**
  - `checkpoint_reached` (`kind`, `node_id`, `details`);
  - `adaptation_started` (`adaptation_id`);
  - `adaptation_proposed` (`adaptation_id`, `status`, `class` `params` | `structural`, `changes`, `auto`);
  - `adaptation_decided` (`outcome`, the accepted op indices, `source` `auto` | `autonomous` | `person` | `expired`);
  - `spec_adapted` (`revision`, `adaptation_id`, op counts by kind, the changed node ids);
  - `checkpoint_skipped` (`reason`);
  - the Architect's usage as a run-level `usage` event (node id null, as the repo profile's is).
- **API:**
  - `GET /runs/{id}` returns `spec` as the current revision, plus `spec_revision`;
  - `GET /runs/{id}/spec-revisions` lists every revision, and `?revision=n` returns one;
  - `GET /runs/{id}/gate` and `waiting_gate` carry `adaptation`: the draft id, the checkpoint, the ops, the class, the estimate change and any issues;
  - the policy `GET`/`PUT` carry the two settings;
  - audit entries: `adaptation.proposed`, `adaptation.applied` (with its source), `adaptation.rejected`, `adaptation.expired`.
- **Monitor (the "Done when").** An **adaptation card** in the run console, built on 9.5's proposal block, which is moved to `@/architect/proposal-block` and shared:
  - **The checkpoint as a sentence:** "build failed", "the reviewer sent the work back twice" or "the plan has 9 tasks, about $4.10 over the budget".
  - **The changes:** each change with its rationale, the Architect's answer (sanitised Markdown), rounds, `Money` and the estimate change (`EstimateDelta`).
  - **While it waits:** Accept all, Accept selected (N) and Reject, with `A`/`R` as on the approval dock. The banner reads "Waiting for your decision on the Architect's proposal", with `ExpiresIn`.
  - **Once decided:** "Applied on its own (parameter tweak)", "Applied on its own (Autonomous run)", "Accepted 2 of 3 changes" or "Rejected".
  - **In the step list:** each adaptation is a row at the place it happened.
  - **On the run map:** it previews the selected changes with `diffSpecs`/`DiffBadge` while a card is open. After that, it draws the current revision with "Revision 2" and a link to the earlier ones.
  - **In the Inbox:** it lists a waiting proposal with the same card.
  - **In Settings › Limits and budgets:** a switch "Let the Architect adapt runs at checkpoints" with one line on what applies on its own, and "Adaptations per run".
- **Spec updates in the same PR:**
  - tech-stack: "Runtime adaptation (API contract)", "UI design system → Runtime adaptation (9.8)" and decisions-log rows;
  - roadmap: 9.8's Plan link;
  - lessons, if the real run teaches one;
  - CHANGELOG.

### Out of scope

- Proposals at other moments (a gate rejected, a breaker pause, a run that completed) and a person asking the Architect to change a running run in chat. These could be later Milestone 9 or 18 phases.
- Adapting runs that started before this phase, or a run whose spec revision another adaptation is changing (one at a time, by the run's lease).
- Changing a running run's spec by hand from the console. Only the Architect proposes revisions here.
- Writing a revision back to the stored workflow. A person can do that later from the builder, and 9.9 learns from revisions.
- A rerun that carries revisions. A rerun from the beginning or from a step uses the run's original spec (12.4 unchanged); the current revision is open question 2.
- Calibrating the thresholds of `plan_off_estimate`. They are placeholders, like 9.6's constants, until 9.10's evaluation set.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Checkpoints | All three from the product spec | User's choice: the product spec's full list |
| How a change applies | In place, on a new revision of the run's spec | User's choice. It keeps one run and one history (principle 1). A spike de-risks LangGraph resume on a changed graph first, and op kinds that cannot apply in place are refused, not worked around |
| Autonomous runs | Structural changes apply on their own, within the budget left | User's choice, as the product spec says. Gates are untouched, since the validator refuses an ungated write. Over the budget, it waits for a person |
| Default | Off. Workspace `adapt_runs`, overridden by the workflow's `adapt` | User's choice. Every existing run and test is unchanged, and each checkpoint costs an Opus call |
| Who decides "parameter tweak" | The platform, with `classify_ops` and the `AUTO_PARAMS` allowlist | Principle 2. Tools, provider, paths and gates change what a run may do, so they are always structural |
| What may change | Open nodes only (not started, or about to run again) | A completed node's output is already in the state. Changing it would make the history lie |
| A reviewer that rejects twice | A loop with two passes in a row with `until` false and a pass left | This one rule covers a reviewer's verdict and an evidence send-back. Lesson 13: never pause on the last pass |
| Plan off the estimate | Projected cost over the budget, or more than twice the past mean task count (5 runs or more) | 9.6's range for a hub is 1 to `max_workers`, which a plan can never leave. Cost and history are the real signals |
| Where the Architect runs | In the worker's attempt, as a draft row of kind `adaptation` | It reuses 9.4's events, rounds, cost and cancel, and keeps the sandbox and the lease while it thinks |
| Its cost | The run's: a run-level `usage`, counted toward the budget | Principle 6 and the mission's budget rule. An adaptation never starts with no budget left |
| Expiry of a waiting proposal | Cancels the run (11.3) | One rule for every approval nobody gives |
| Cap | `max_adaptations` per run, default 2, range 0 to 5, frozen | A run cannot loop on the Architect |

## Open questions

1. **Plan threshold values.** The factor (2× the mean task count) and the 5-run floor are placeholders until 9.10 measures them.
2. **Reruns.** Should a rerun from a step offer to start from the latest revision instead of the original spec? Not in 9.8. It will be decided once a real adapted run has been read.

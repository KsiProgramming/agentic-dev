# Plan: Runtime adaptation at checkpoints

Read `specs/lessons.md` before groups 1 to 5: they change the engine and what an agent receives. The order keeps `main` working after each group. Adaptation is off by default, so nothing changes for existing runs until group 6 lets a workspace turn it on.

## 1. Spike: resume in place on a changed spec

- [ ] Engine tests (`packages/engine/tests/test_adapt_resume_spike.py`) that pause a run at a checkpoint, apply ops to the spec, recompile, and resume from the same thread with the Postgres checkpointer (Testcontainers):
  - a `setParam` on the failed step: it runs again with the new instructions, and the steps that completed do not run again;
  - `addNode` after the paused step, `removeNode` and `wrap` on steps that have not started, `connect`/`disconnect` among them;
  - at a loop's pass boundary: a change to the body applies from the next pass, and the pass count is kept;
  - at an orchestrator's plan: the plan is kept when the orchestrator did not change, and planned again when it did;
  - a change inside a map or a parallel that has not started.
- [ ] Record in `findings.md` which op kinds resume safely and the checkpoint shape each relies on (`next`, `tasks`; lesson 7). Every unsafe kind becomes `not_in_place` in group 2.
- [ ] Commit the spike tests that pass as regression tests, and drop the rest.

## 2. Spec, policy and the pure rules (engine)

- [ ] `WorkflowSpec.adapt: AdaptSettings | None` (`enabled`, `checkpoints`: a list of `step_failed`, `reviewer_rejected` and `plan_off_estimate`). Export it with `scripts/export_workflow_schema.py` (schema, manifests, fixtures).
- [ ] `Policy.adapt_runs` (default `False`) and `Policy.max_adaptations` (default 2, range 0 to 5), with `resolve_adaptation(spec, policy)`, frozen in `runs.policy`.
- [ ] `agentic_engine.adapt`:
  - `open_nodes(spec, progress, checkpoint)`: which nodes may change;
  - `adapt_issues(before, after, open)`: `adapt_frozen`, and `not_in_place` from group 1;
  - `classify_ops(before, ops, open)`: `params` | `structural`, with `AUTO_PARAMS`;
  - `checkpoint_text(checkpoint)`: the fixed sentence the console and the Architect both read.
- [ ] `ValidationIssue.code` gains `adapt_frozen` and `not_in_place`.
- [ ] Unit tests: every `AUTO_PARAMS` path; `tools`, `provider`, `paths`, a gate's parameter and a publisher's parameter are structural; a frozen node is refused; and `schemas/fixtures/adapt-classify.json` keeps the web's mirror alike.

## 3. Engine checkpoints and the in-place resume

- [ ] Interrupt points in `graph/compile.py`:
  - after a top-level step's `node_failed` when `step_failed` is on;
  - at the loop's pass boundary for `reviewer_rejected` (two `until` false passes in a row, a pass left; lesson 13);
  - between `plan_made` and the first task for `plan_off_estimate`, from the frozen `plan_baselines`, the budget meter and `estimate_spec`.
- [ ] `graph/run.py`:
  - `_paused_at_checkpoint`, modelled on `_paused_by_breaker`, writes `checkpoint_reached` and ends the attempt `waiting`;
  - a policy stop, a cancel or a breaker is never a checkpoint.
- [ ] `resume_workflow(..., adaptation=AdaptationDecision)`:
  - writes `adaptation_decided`, and `spec_adapted` when a revision applies;
  - resumes on the revision's compiled graph;
  - on a reject, goes on as without adaptation (the step's failure ends the run, the loop takes its pass, the plan runs);
  - when the orchestrator changed, writes `plan_dropped` and asks its hub again.
- [ ] Tests on the fake runtime, one per checkpoint:
  - with adaptation off, the run is identical to today (same events, byte for byte, on the AC-2 and docs fixtures);
  - a cut-off at each point of a checkpoint resumes correctly (lesson 7).

## 4. Store and migration

- [ ] Alembic `0051_runtime_adaptation`:
  - `run_spec_revisions`, with an append-only trigger as for `workflow_versions`;
  - `runs.spec_revision`, `runs.adaptations` and `runs.plan_baselines`;
  - `architect_drafts.kind` gains `adaptation`, plus `run_id_adapted` and `checkpoint`;
  - `workspace_policies.adapt_runs` and `max_adaptations`.
- [ ] `agentic_store.run_revisions`:
  - `add_revision` (locks the run and checks `base_revision`);
  - `current_spec`;
  - `list_revisions`.
- [ ] `agentic_store.baselines.plan_baselines`: the mean tasks per plan over the last 20 completed runs, counted from 5. `create_run_in` freezes it.
- [ ] `pending_adaptation(sessions, run_id)`, beside `pending_breaker_pause`.
- [ ] The sink keeps `runs.adaptations` and `waiting_gate.adaptation`.
- [ ] Store tests: append-only, workspace scoping, the lost-lease writer writes nothing.

## 5. Worker: the Architect at a checkpoint

- [ ] `agentic_worker.adapt.adapt_at_checkpoint(...)`. It:
  - checks the cap and the budget left (`checkpoint_skipped` otherwise);
  - creates the `adaptation` draft row;
  - runs `propose_ops` with an `AdaptSession` (current revision as base, the open nodes, `require_rationale`, no template);
  - writes the Architect's events to `architect_draft_events` and its usage as a run-level `usage` event (counted toward the run's budget meter).
- [ ] `architect_adapt_request`: `ARCHITECT_INSTRUCTIONS` and `ADAPT_INSTRUCTIONS`.
  - The instructions: the smallest change that addresses the checkpoint; a parameter tweak when it is enough; only open nodes; a rationale for every node added; propose nothing and say why when no change can help; `OPS_REFERENCE`.
  - The input, each between tags with `<` escaped: `<checkpoint>` (the kind; the error, the step's last answer, the reviewer's feedback per pass or the plan's tasks, each cut at 4,000 characters), `<run-progress>` (completed, failed, not started) and `<base-workflow>`.
  - The request comes through `RunContext` (lesson 8). A rejection by a person is passed on with what it meant (lesson 18).
- [ ] The outcome is read from the session, never from the model's text:
  - a valid `params` change → `add_revision`, `source: auto`, queued again;
  - a valid `structural` change in an Autonomous run whose revision's estimate fits the budget left → `source: autonomous`;
  - anything else valid → the run waits with `waiting_gate.adaptation`;
  - not valid, nothing proposed, or a provider failure → `checkpoint_skipped`, and the run resumes as without adaptation.
- [ ] Main loop (`main.py`): after an attempt ends `waiting` at a checkpoint, run the adaptation in the same lease. A decision resumes on `current_spec` with `AdaptationDecision`.
- [ ] Tests:
  - `test_the_adaptation_request_is_what_it_should_be` (node, tools, provider, model, instructions, input, no rationale leaking into run agents);
  - one per outcome;
  - Autonomous over the budget waits;
  - the cap is reached;
  - a worker restart during the Architect call (the draft's 9.4 recovery) leaves the run waiting, never double-applied.

## 6. API

- [ ] `GET /runs/{id}`: `spec` is the current revision, plus `spec_revision`. `GET /runs/{id}/spec-revisions` (`?revision=n`).
- [ ] `GET /runs/{id}/gate` and the summaries' `waiting_gate`: `adaptation` (`draft_id`, `checkpoint`, `text`, `ops`, `class`, `estimate_delta`, `issues`).
- [ ] `POST /runs/{id}/approvals` with `adaptation: {ops?: [indices]}`:
  - approve is all ops or the chosen ones, re-checked;
  - reject;
  - refusals: `422 adaptation_decision_invalid` (edits, selections, comments), `409 adaptation_no_longer_valid` with its issues.
- [ ] Audit entries: `adaptation.proposed`, `adaptation.applied`, `adaptation.rejected` and `adaptation.expired`.
- [ ] `GET`/`PUT /workspaces/{id}/policy`: `adapt_runs` and `max_adaptations`.
- [ ] Regenerate the OpenAPI client. API tests for every code above.

## 7. Web: the adaptation card and its places

Read tech-stack → UI design system, `design-language.md` and `web/AGENTS.md` first.

- [ ] Move the 9.5 proposal block into `@/architect/proposal-block` (the chat keeps its behaviour and its tests pass unchanged), and mirror `classify_ops` (`@/architect/adapt`) against the fixture.
- [ ] Timeline: fold `checkpoint_reached`, `adaptation_*`, `spec_adapted` and `checkpoint_skipped` into `Step.adaptations` and the run's revisions.
- [ ] `AdaptationCard` (`web/src/runs/console/adaptation-card.tsx`):
  - the checkpoint sentence;
  - the proposal block;
  - the answer (`AgentMessage`), rounds, `Money` and `EstimateDelta`;
  - the decided states;
  - Loading, Empty and Error states.
- [ ] Banner: "Waiting for your decision on the Architect's proposal", with `ExpiresIn`. The dock's `A`/`R` keys.
- [ ] A step-list row per adaptation.
- [ ] Run map: a preview with `diffSpecs`/`DiffBadge` while a waiting card is open, and "Revision N" with the earlier ones one click away.
- [ ] Inbox: a waiting proposal with the same card.
- [ ] Settings › Limits and budgets: the switch and "Adaptations per run".
- [ ] Status through `StatusBadge` and `displayStatus`, values through `@/components/display`, and every piece of model text shown as text or sanitised Markdown.
- [ ] Unit tests (`adaptation-card.test.tsx`, timeline, Inbox, settings). An e2e spec `adaptation.spec.ts` on the fake stack (a scripted failing step, then a structural proposal, then accept some, then the run goes on) with axe and the 375/1440 layout shots.

## 8. Specs, real run and wrap-up

- [ ] tech-stack:
  - "Runtime adaptation (API contract)";
  - "UI design system → Runtime adaptation (9.8)";
  - the Run console and Inbox lines;
  - decisions-log rows (in-place revisions, `AUTO_PARAMS`, the three checkpoint rules, expiry, cap).
- [ ] roadmap: 9.8's Plan link. The product spec needs no change: it already matches.
- [ ] A real run on Copilot on a real repo, with adaptation on and three cases: a step made to fail (a parameter tweak that applies on its own), a reviewer that rejects twice (structural, approved in the console), and an Autonomous run (structural, applied on its own). Read each step and the Architect's activity in the console. Record the result in `findings.md`, and in `lessons.md` if anything went wrong that the tests did not catch.
- [ ] Look at the card, the banner, the map preview and the Inbox at 375 and 1440 px, in light and dark.
- [ ] CHANGELOG entry under `[Unreleased]`.

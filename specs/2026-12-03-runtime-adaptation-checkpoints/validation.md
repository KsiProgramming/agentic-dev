# Validation: Runtime adaptation at checkpoints

## Done when (from roadmap)

> Proposal cards appear in the monitor

Made checkable: for a run with adaptation on, each of the three checkpoints shows an adaptation card in the run console with the checkpoint, the changes and their rationale, the cost and the decision.

- A parameter tweak is applied on its own and says so.
- A structural change waits for Accept all, Accept selected or Reject. An Autonomous run is the exception: there it is applied on its own and says so.
- After an accepted change, the run goes on in place on the new revision.

## Automated checks

Engine (`packages/engine`):

- [ ] Spike regression tests (`test_adapt_resume_spike.py`) cover every op kind that `findings.md` lists as safe in place. Every kind marked unsafe is refused as `not_in_place`.
- [ ] `classify_ops`: every `AUTO_PARAMS` path is `params`. `tools`, `provider`, `paths`, breakers, a gate's parameter, a publisher's parameter and any add, remove, move or wrap are `structural`. The fixture `adapt-classify.json` passes in Python and in the web mirror.
- [ ] `adapt_issues`: a change to a completed node is `adapt_frozen`. The failed step, a loop body with a pass left and the orchestrator at its plan are open.
- [ ] Checkpoint detection:
  - `step_failed` fires on a failed top-level step, and never on a policy stop, budget stop, cancel, expiry or breaker;
  - `reviewer_rejected` fires after two `until`-false passes in a row, and never on the loop's last pass (lesson 13);
  - `plan_off_estimate` fires on the budget projection and on the baseline rule, and not under 5 runs.
- [ ] With adaptation off, the events of the AC-2, docs and orchestrator fixtures are unchanged.
- [ ] Resume: completed nodes are not run again. The failed step runs again from its start. An orchestrator that changed writes `plan_dropped` and plans again. A reject goes on as without adaptation. A cut-off before, during and after the checkpoint resumes correctly (lesson 7).
- [ ] A revision that adds an ungated write is not valid, so it is never applied, even in an Autonomous run.

Worker and store (`packages/worker`, `packages/store`, Postgres via Testcontainers):

- [ ] `test_the_adaptation_request_is_what_it_should_be`. It checks the node, the tools (draft tools without template tools), the provider and model, `ADAPT_INSTRUCTIONS` with `OPS_REFERENCE`, and the tagged input with `<` escaped. Repo or model text never appears outside its tag.
- [ ] One test per outcome:
  - auto params;
  - Autonomous structural;
  - Autonomous over the budget waits;
  - a person approves all;
  - a person approves some;
  - reject;
  - not valid;
  - no proposal;
  - provider failure;
  - cap reached;
  - no budget left.
- [ ] The adaptation's usage is a run-level `usage` event, counted in the run's cost and the budget meter.
- [ ] A worker restart during the Architect call never applies a revision twice, and the run stays recoverable (12.1, 9.4 recovery).
- [ ] `run_spec_revisions` is append-only (a trigger refuses `UPDATE` and `DELETE`). Workspace scoping holds, and a writer that lost its lease writes nothing.

API (`packages/api`, run from the package directory):

- [ ] `GET /runs/{id}` returns the current revision and `spec_revision`. `GET /runs/{id}/spec-revisions` and `?revision=n` work.
- [ ] `GET /runs/{id}/gate` carries `adaptation`.
- [ ] Approvals: approve all, approve some, reject, `422 adaptation_decision_invalid` and `409 adaptation_no_longer_valid`.
- [ ] The policy `GET`/`PUT` round-trip `adapt_runs` and `max_adaptations`, with their range check.
- [ ] The audit entries are written.

Web (`web/`):

- [ ] `pnpm lint && pnpm typecheck && pnpm test`. The chat pane's tests pass unchanged after the proposal block moves.
- [ ] `adaptation-card.test.tsx`: waiting, auto, autonomous, partial, rejected, skipped, loading, error. Model text is rendered as text, never as HTML.
- [ ] Timeline folding of the new events. The Inbox lists a waiting proposal. The settings switch and its range.
- [ ] `pnpm test:e2e`: the new `adaptation.spec.ts` on the fake stack passes. `a11y.spec.ts` (axe) finds no serious issue, and `layout.spec.ts` covers the card at 375 and 1440 px.

Repo-wide:

- [ ] `uv run pyright` (strict) and ruff are clean, and the exported schemas and fixtures are current.
- [ ] `scripts/check_roadmap.py` passes, and so does the CHANGELOG check.

## Manual / demo checks

- [ ] **Real run on Copilot** (lessons rule 1; never Claude for real runs). Use a workspace with `adapt_runs` on and a real repo, and run three cases:
  1. A workflow whose agent step fails, for example with a typed output it cannot meet.
     - Expected: `checkpoint_reached`, then the Architect's proposal; an `instructions` tweak is applied on its own; the step runs again and the run goes on.
  2. A review loop whose reviewer sends the work back twice.
     - Expected: a structural proposal (for example an added check step) waits.
     - Then: accept it in the console; the run goes on in place on revision 2, and the map shows the change.
  3. An Autonomous run (9.7) that reaches a checkpoint with a structural proposal within budget.
     - Expected: it is applied on its own; the card says "Applied on its own (Autonomous run)"; write gates still wait in the Inbox.
- [ ] Read each Architect activity and each resumed step in the console's Activity tab. The Architect received the checkpoint as data, changed only open nodes and gave a rationale for each. Record the findings in `findings.md`.
- [ ] Look at the card, the banner, the run map preview and the Inbox at 375 and 1440 px, in light and dark.
- [ ] Turn the workspace switch off and run a failing workflow. It fails exactly as before 9.8, with no new event.

## Merge criteria

- [ ] All automated checks above pass in CI.
- [ ] tech-stack has "Runtime adaptation (API contract)", the UI section and the decisions-log rows. The roadmap row links this plan, and the CHANGELOG has an entry under `[Unreleased]`.
- [ ] `findings.md` records the spike and the real run. `lessons.md` has an entry if the real run caught something the tests did not.
- [ ] No secret, token or file content appears in events, audit details or the Architect's input beyond the capped, tagged checkpoint data.
- [ ] Adaptation is off by default: existing runs, templates and e2e specs are unchanged.

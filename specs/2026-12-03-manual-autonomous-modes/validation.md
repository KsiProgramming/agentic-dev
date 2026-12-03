# Validation: Manual and Autonomous modes

## Done when (from roadmap)

> Autonomous run starts immediately and still stops at write gates

Made checkable:

- An Autonomous draft that ends valid and passes the guardrails has a queued run, with no accept call and no person in between.
- That run waits at its first write gate (the PR gate of Generate docs), and nothing is pushed until a person approves it.

## Automated checks

### Store (`packages/store`, run from the package directory)

- [ ] `launch_draft`:
  - creates one workflow (v1 the template's spec, v2 the ops) and one queued run with `trigger: architect`, `architect_draft_id`, the draft's repo, provider, connection and goal as input, and the budget in its policy;
  - sets `draft.run_id`, all in one transaction.
- [ ] A second `launch_draft` on the same draft creates nothing. A worker that lost its lease writes nothing.
- [ ] `create_run_in` + wrapper: the existing `create_run` tests pass unchanged.
- [ ] Migration `0050` upgrades and downgrades on a database holding 9.6 drafts; old drafts read as `assisted`.

### Worker (`packages/worker`)

- [ ] `autonomous_guardrails` returns the right reason for each case: `not_from_template`, `unpriced`, `over_budget`, `needs_input`. `run_refused` is returned for a `PolicyViolationError` and for a `ProviderGapError`.
- [ ] A valid Autonomous draft → run queued and enqueued.
- [ ] An `invalid`, `no_proposal`, `failed` or cancelled draft → no run, no workflow.
- [ ] A guardrail that fails → the draft stays `valid`, unaccepted, with `launch.reason`.
- [ ] A worker killed after the commit, before the enqueue → the 12.1 sweep queues the run once.
- [ ] The Autonomous run on the fake runtime reaches `gate_waiting` at the PR gate, with no `github.openPR` call and no push before approval.
- [ ] `test_the_manual_request_is_what_it_should_be`: the tools have no `propose_ops`, and the instructions and input are pinned.
- [ ] A Manual turn ends `answered` with no ops.
- [ ] The existing request tests pass unchanged: `test_the_draft_request_is_what_it_should_be` and the chat request test.

### API (`packages/api`, run from the package directory)

- [ ] `POST /architect/drafts` with `mode: autonomous` answers `422 autonomous_disabled`, `autonomous_needs_new_base` or `autonomous_needs_budget` in the right cases, and stores nothing.
- [ ] `202` with the resolved budget stored.
- [ ] `POST /architect/threads` refuses `autonomous` and accepts `manual`.
- [ ] `DraftView` carries `mode`, `budget_usd`, `launch` and `run`; `ThreadView` carries `mode`.
- [ ] `GET /runs` and `GET /runs/{id}` show `trigger: architect` with `architect_draft_id`.
- [ ] The workspace policy `GET`/`PUT` round-trips `allow_autonomous`, off by default, with its audit entry.

### Web (`cd web`)

- [ ] `pnpm lint && pnpm typecheck && pnpm test`, with unit tests for:
  - the goal sheet's modes and the conditions that hide Draft and run;
  - the budget field and the refusals on their fields;
  - the draft page's Started run and its reasons;
  - the chat pane's Suggest only mode with no proposal block;
  - the trigger text;
  - the settings switch.
- [ ] `pnpm test:e2e`, including `a11y.spec.ts` and `layout.spec.ts`:
  - Draft and run → Started run → the run console's approval dock at the PR gate;
  - Manual chat;
  - the switch hides the mode.

### CI

- [ ] Every job green: lint, type check, Python tests, web unit, e2e, the changelog check and the roadmap check.

## Manual / demo checks

- [ ] **Real Copilot run** (dev stack, a real repo):
  1. Run Generate docs once by hand, so it has baselines.
  2. Settings › Limits and budgets: turn on "Let the Architect start runs on its own".
  3. Goal sheet: "Document this repo", Draft and run, budget $2, Copilot. **Expected:**
     - the draft page shows Valid, "Based on Generate docs", a priced estimate and "Started run";
     - Open run shows the console with the trigger "Architect · draft …", running, then waiting at the PR gate;
     - nothing is pushed until it is approved in the Inbox.
  4. Read the draft's Activity and the run step by step in the console, and record what each step received in `findings.md`.
- [ ] **Fallback:**
  - a goal no template fits (Draft and run) → Valid, not started, "No template fits this goal, so the Architect did not start a run. Review it and create the workflow.";
  - a budget below the estimate → "over budget" sentence.
- [ ] **Manual:** on the created workflow, start a Suggest only conversation and ask "what would you change?". **Expected:** a text answer that cites `validate`'s result, and no proposal block.
- [ ] **Refusals:** with the switch off, Draft and run is not offered and the API answers `autonomous_disabled`. Draft and run is not offered for "Change a workflow".
- [ ] **Screens:** the goal sheet, draft page, chat pane, run console header and settings switch at 375 and 1440 px, in light and dark.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] The real Copilot run is read step by step and its `findings.md` is committed in this folder.
- [ ] tech-stack, mission, roadmap (9.7 links this plan) and `CHANGELOG.md` are updated in the same PR. Lessons gets an entry if the real run found what tests missed.
- [ ] No goal, repo content, token or connection id from the real run is written in the committed files beyond what `findings.md` needs.
- [ ] No gate can be approved, skipped or shortened by anything this phase adds. A reviewer checks this by searching the diff for gate decisions.

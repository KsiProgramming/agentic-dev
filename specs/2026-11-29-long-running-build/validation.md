# Validation: Long-running build

## Done when (from roadmap)

> A ten-feature build runs until every feature passes or its budget is spent; the coding agent cannot mark a feature as passing; the console shows progress by feature

## Automated checks

- [x] **Spec and validation** (`packages/engine/tests`):
  - a features loop with `max_iterations` above 5 and up to `feature_passes` validates;
  - a features loop above the cap fails with `features_cap_exceeded`;
  - a coder that does not `start_from` the initializer fails with `features_without_frozen_tests`;
  - a node other than the initializer that writes `features.json` is refused;
  - a malformed block fails with `features_invalid`.
- [x] **Ten features run to the end** (fake runtime): a ten-feature build runs until every feature passes; the loop ends with "all features pass", and `features_checked` events show the passing count rising.
- [x] **Budget stops it**: the same build with a budget too small for ten features stops at the budget (3.3) with features still failing, and the end reason says so.
- [x] **The coder cannot mark a feature passing** (the `protected_path_refused` refusal is 13.5's own test, not repeated here):
  - the coder has no tool that writes `features.json`;
  - a write to the frozen tests or to `init.sh` is refused with `protected_path_refused`;
  - a coder answer claiming "F-003 passes" does not change its state;
  - only a `build.test` result changes it.
- [x] **Grading rules**:
  - a test that already passed at the baseline does not prove its feature;
  - a feature that regresses goes back to failing;
  - after `max_attempts` passes, the feature is Stuck and the next one is named;
  - a Node module's features read `not_checked` with their reason;
  - a smoke failure is reported, and the next pass is told about it.
- [x] **Baseline send-back**: an initializer whose feature has no failing test is sent back without a person, and never on the loop's last pass (lessons 13).
- [x] **What each agent receives** (lessons 1): a test asserts that each pass's coder gets the named feature, the feature list, the progress, its branch's git log and the last smoke result, as data, and starts with no earlier conversation.
- [x] **Resume**: a worker killed mid-loop resumes with feature state and the coder's commits intact (1.3, 12.2), tested on the checkpoint and the fake integrator. A rerun from a step (12.4) is not tested separately: the state is in the checkpoint, as in a resume.
- [x] **Guardrails still hold** (the trifecta check is tested on the template; a breaker's watch is the engine's own for the coder's steps, and none trips in a build): the circuit breakers (13.7) and the trifecta check (13.9) behave as specified on a features loop, and the template passes validation.
- [x] **Smoke runner** unit tests (scripted sandbox): network `none`, timeout, missing script, failing exit with fixed reasons, output tail capped and redacted.
- [x] **Web** (`cd web`): `pnpm lint && pnpm typecheck && pnpm test`. Features view tests cover the loading, empty and error states and one badge per feature state.
- [ ] **E2E** (`pnpm test:e2e`): layout screenshots of a run with a features loop at 375, 768 and 1440 px, and axe with no serious issues.
- [x] **Backend**: `uv run ruff check` and `ruff format` are clean; the engine suite (1607) and the web suite pass. The tools suite passes except four `test_scan_base_config` docker tests, and the worker suite except `test_build_runtime` and `test_copilot_setup` (the fake stack): none touches 13.10. The API suite passes except `test_run_summaries` (a gate's `breaker` and `reason` keys), `test_stream_delivers_a_live_run_in_order` (a read timeout) and `test_templates`' SDD options (13.6's `review_*`), which fail on code 13.10 does not change. `uv run pyright` reports only the errors `main` already has, none in the 13.10 files. API tests were run from `packages/api`.

## Manual / demo checks

- [ ] **Smoke job for real** (lessons 14): on a real Node repo and a real Python repo, the smoke job restores the packages, then runs `init.sh` with no network and reports passed. An `init.sh` that exits 1 reports `smoke failed (exit 1)`. Results go in `findings.md`.
- [ ] **Real run** (lessons rule 1, on Claude or Copilot): start "Long-running build" on a small Python repo with 3 to 4 features and a budget.
  - Approve the initializer's gate after checking the baseline shows every feature failing.
  - Read every pass's Activity in the console: each coder got one named feature, read the progress and the git log, and committed. No coder touched the tests or `init.sh`.
  - The run ends with every feature passing, or at the budget. Record the cost, passes used and any problems in `findings.md`.
- [ ] **Console**: the run's loop step shows "N of M features passing", one badge per feature and the pass where each first passed, rather than a step row per pass. Check at 375 and 1440 px, in light and dark.
- [ ] **Clean clone** (lessons 12): `git status --short` lists every new file, and the tests pass on a fresh clone.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] `specs/tech-stack.md` has the API contract, the UI entry and the decisions-log rows. `lessons.md` rule 1 names Claude or Copilot. The roadmap row links this plan. `CHANGELOG.md` has its entry under `[Unreleased]`.
- [ ] `findings.md` records the smoke job's real runs and the real template run.
- [ ] No secrets or tokens in events, smoke output or `progress.md`.
- [ ] Every frontend rule in `CLAUDE.md` is followed, or any exception is stated in the PR and written into tech-stack.

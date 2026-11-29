# Plan: Long-running build

Engine first, then the UI. Each group leaves `main` green. Read `specs/lessons.md` before groups 2 to 5: rules 1, 5, 7, 13, 14 and 15 apply directly.

## 1. Spec, schema and validation

- [x] `packages/engine/src/agentic_engine/spec/models.py`:
  - add `FeaturesLoop` (`artifact`, default `features.json`; `node`; `smoke`, default `init.sh`; `max_attempts`, default 3) as `LoopNode.features`;
  - with `features` set, `max_iterations` is checked against the new `feature_passes` limit, not `loop_iterations`;
  - with `features` set, `until` is optional (all passing ends the loop).
- [x] `packages/engine/src/agentic_engine/policy.py`, API workspace models, store model and Alembic migration: add `feature_passes` (platform ceiling 100; a workspace may lower it).
- [x] `schemas/features.v1.json` and a Pydantic `FeatureList` model (`id` pattern `F-\d{3}`, `title`, `description`, `tests`, `passes`).
- [x] Validation issues, with tests in `packages/engine/tests`:
  - `features_invalid`;
  - `features_without_frozen_tests` (the coder must `start_from` the initializer, with a gate between them);
  - `features_cap_exceeded`;
  - a `writes` of the features artifact by any node other than the initializer.
- [x] Node manifest and JSON Schema export, so the side panel edits `features` (5.4) with no frontend change.
- [x] `specs/tech-stack.md`: a "Long-running build (API contract)" section, plus decisions-log rows for the artifact-not-file choice and the `feature_passes` limit.

## 2. Verify step and smoke job (engine and tools)

- [x] `packages/tools/src/agentic_tools/build`: add a smoke runner. It runs `sh <smoke>` from the writer's archived tree (`node`) in a job container with network `none`, after the module's restore, with a timeout (`BuildLimits.smoke_s`, 300 s).
  - The result is `{status: passed | failed | could_not_run, exit_code, output_tail}`. The tail is at most 4 KB and secrets are redacted.
  - Reasons are fixed phrases: `smoke script not found`, `smoke timed out`, `smoke failed (exit N)` (lessons 14).
- [x] `packages/engine/src/agentic_engine/features.py`:
  - `verify_features(state, loop)`: smoke, then `build.test {node, select: ids}`, then each feature's state worked out against the baseline (pass on change, not passed at baseline; regressions; `not_checked` for Node, with its reason);
  - writes the next `features.json` version and the `features_checked` event.
- [x] Baseline: verify after the initializer, before its gate.
  - A feature with no linked test, or with a test that already passes, sends the initializer back.
  - Settle the open question here. The send-back shares lessons 13's pass count (`rounds_left`).
- [x] `progress.md`: after each pass, the engine appends the coder's answer and the verify summary as a new artifact version.
- [x] Unit tests for the state machine: passing, failing, regressed, stuck after `max_attempts`, `not_checked`, and a smoke failure.

## 3. Features loop in the compiler

- [x] `packages/engine/src/agentic_engine/graph/compile.py`: a loop with `features` runs body → verify on each pass. It ends when all features pass, when `max_iterations` is reached or when the budget is spent (with a clear end reason each time).
- [x] The coder's input on each pass, built from the run's state (never from model output), as data sections:
  - `## Feature to build` (the named feature);
  - `## Features` (the current list);
  - `## Progress` (`progress.md`, capped);
  - `## Git log` (the coder branch's log, capped at 50 commits);
  - `## Smoke` (the last result).
- [x] Feature state lives in the checkpointed state, so a resume or a rerun from a step (12.4) gives the same answer (lessons 7). The coder's commits are saved each pass (12.2).
- [x] Engine tests, including ones that assert what each pass's agent receives (lessons 1):
  - a ten-feature build on the fake runtime runs to all passing;
  - the same build with a budget stops when the budget is spent;
  - the coder cannot change the frozen tests or `init.sh` (13.5 refusal), and has no way to write `features.json`;
  - a worker killed mid-loop resumes with feature state intact.
- [x] Check that the circuit breakers (13.7) and the lethal trifecta check (13.9) treat a features loop correctly. Add a test for each. Done: the template passes the trifecta check (test); the verify step is the engine's own, so a breaker watches the coder's steps as any agent's, and a test shows none trips in a build.

## 4. "Long-running build" template

- [x] `packages/engine/src/agentic_engine/templates/long_build.py`, registered in the gallery:
  - input: a request (required) or a spec file (7.7);
  - initializer: a writer with read and write tools; `output_schema` is the features schema, `writes: features.json`;
  - `approve_plan` gate: shows the features, `init.sh`, the tests' diff and the baseline;
  - `build` features loop: the coder, with `start_from: initializer`;
  - an evidence gate (13.3) on the coder;
  - `github.openPR`.
- [x] Instructions follow lessons' rules for workflows: each agent is told what its input is, and what its tools read.
- [x] Template tests: the spec validates, it passes the trifecta check, and a fake run reaches the PR gate.

## 5. API and console Features view

- [x] `GET /runs/{id}`: return `features` (the latest summary: counts by state, passes used and the cap). The OpenAPI client is regenerated.
- [x] `web/src/runs/console/features-view.tsx`, inside the loop's step:
  - a `StatStrip` (features passing N of M, passes used against the cap, cost as `Money`);
  - a feature list: id in the mono font, title, a `StatusBadge` for each state (through the status maps, never a hand-made pill) and the pass where it first passed;
  - the smoke result for each pass;
  - passes one click away;
  - `LoadingState`, `EmptyState` and `ErrorState`.
- [x] Add each feature state to the status maps (`badgeStatus` and `statusLabel` in `@/runs/summaries`, `displayStatus` in `@/runs/status`). Done as `FEATURE_BADGE` and `SMOKE_BADGE` in `@/runs/features`, through `StatusBadge`, beside the run status maps.
- [x] `specs/tech-stack.md` → UI design system: a "Feature progress (13.10)" entry.
- [x] Vitest for the view's states and badges.
- [ ] Playwright layout and axe specs for a run with a features loop (not written: the e2e stack's fake tools cannot grade tests, see `findings.md`).

## 6. Real runs, specs and changelog

- [ ] Run the smoke job once for real on a Node repo and a Python repo, offline after the restore, including a failing `init.sh` (lessons 14). Record the results in `specs/2026-11-29-long-running-build/findings.md`.
- [ ] Do a real run of the template on Claude or Copilot: 3 to 4 features on a small Python repo, with a budget set. Read every step's Activity in the console, check what each pass received against the step list, and record the cost and any problems in `findings.md`.
- [x] `specs/lessons.md` rule 1 and the roadmap's intro: change "a real run with Claude" to "a real run with a real provider (Claude or Copilot)". Add a lessons entry for anything the real run caught.
- [x] Roadmap row 13.10: add the plan link. Add a `CHANGELOG.md` entry under `[Unreleased]`.

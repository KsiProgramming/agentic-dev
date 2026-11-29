# Findings: Long-running build

What was run for 13.10, and what was not. This file is the record the plan asks for; where a real run is missing it says so, and the phase is not marked done by a fake run (lessons rule 1).

## Run so far

Everything below ran on the fake runtime, on scripted sandboxes or in component tests, on 2026-11-29.

- **Smoke runner** (`packages/tools/tests/test_build_smoke.py`, 17 tests): the restore is the only job with a network and comes first; the script's job runs on network `none` with `BuildLimits.smoke_s`; a failing exit is `smoke failed (exit 1)` with the output tail as data; a missing script (exit 97) is `smoke script not found`; exit 124 is `smoke timed out`; a restore that fails is `could_not_run` and the script never runs; the tail is capped at 4 KB and keeps the end; token-shaped strings and `Bearer` values are taken out.
- **Engine** (`packages/engine/tests/test_features.py`, 34 tests): the spec rules and the grading state machine; a ten-feature build on the fake runtime runs to `all_features_pass`, and `features_checked` shows 0, 1, … 10 passing; a coder that only claims every feature passes changes nothing, and each feature ends stuck after `max_attempts`; the pass limit and the budget end the build with features failing; an initializer whose test already passes is sent back with no person, and never on the plan loop's last pass; each coder pass receives the named feature, the list, the progress, the git log and the smoke result; a run cut off in the third pass resumes with the grading intact and the pass that was cut off runs again.
- **Web**: `FeaturesView` states (loading, empty, error), one badge per feature state, passes one click away, smoke output as text; the timeline folds `features_checked` into the loop's step; the gate strip shows the "Features baseline" tile.

## Not run

| What | Why | What it needs |
|---|---|---|
| The smoke job for real on a Node repo and a Python repo, with a failing `init.sh` (lessons 14) | Needs the sandbox stack with the npm and PyPI egress proxies running; the local stack's dev sandboxes are deleted by the sandbox suites, so it was not started from a session that also runs tests | `docker compose up` with the proxies, then a tool node `build.smoke` on a committed tree of each repo; record `passed`, and `smoke failed (exit 1)` for an `init.sh` that exits 1 |
| The real run of "Long-running build" on Claude or Copilot (3 to 4 features, a small Python repo, a budget) | Needs a provider token and the real stack | Read each pass's Activity in the console: one named feature, the progress and git log read, a commit, no change to the tests or `init.sh`; record the cost and the passes used |
| Playwright layout (375, 768, 1440 px) and axe for a run with a features loop | The e2e stack runs the fake runtime, whose tools cannot grade tests, so a features loop never reaches a pass there; the view is covered by component tests | A recorded run with `features_checked` events replayed in the stack |
| A clean-clone check (lessons 12) | `git status --short` listed every new file at each commit, and `packages/tools/src/agentic_tools/build/` is already un-ignored; a clone was not made | Clone `main` plus this branch and run the suites |

## A real run, on Copilot with a .NET repo (2026-11-29)

Run `2060defc-b224-4ce8-bc35-55094dfb8c9e`: 2 features, $0.024, completed with `all_features_pass` after 5 passes. What it showed:

- The plan gate's baseline check sent the initializer back once with no person, then the person approved. The console showed the progress by feature, the badges and the passes.
- **Bug found: the smoke job failed on every pass** (`NETSDK1004`, no restore): `build.smoke` restored only Node and Python modules, and `init.sh` built with `--no-restore`. Fixed: it restores C# projects on the NuGet network first (scripted tests `test_build_dotnet_test.py`).
- **Bug found: `init.sh` was committed and reached the pull request.** Fixed by keeping the script out of the repo: the initializer answers it as `init_script`, the engine keeps it in `features.json` and runs it from a throwaway copy of the tree.
- **Open: F-001 went regressed, regressed, stuck, then both passed in pass 5.** The grading follows the tests, so either the coder broke F-001 or its tests flipped. Read the Activity of passes 2 to 4 in the console. The fixes above should be re-run to see whether the instability was the failed smoke feedback.

## Things the real run should look at first

These are the places the fake runtime cannot show, so a real run must read them (lessons 1 and 14):

- **Whether an initializer writes tests that run and fail by assertion.** The baseline sends it back when a test has no result, which includes a test that cannot be imported (pytest reports such a test under the module's name, lessons 15). The instructions tell it to stub the code, but only a real model shows whether it does.
- **Whether `init.sh` is a useful smoke script.** It runs with no network after the restore, in the work copy of the first Node or Python module, from the module's directory. A script that needs a service or a tool the image lacks reads `smoke failed` on every pass.
- **Whether the progress and git log read well to a fresh coder**, and whether 6,000 characters of `progress.md` and 50 commits are the right caps.
- **The cost of the baseline run twice** (the plan gate's check and the loop's entry), and of a restore on every pass: the smoke job and `build.test` each restore the module.
- **A Node module's features** read `not checked` with `per-test results are not read for node yet`, and the loop ends at once with `no_feature_left` (nothing it can grade or build). That is deliberate until 13.11.

## Decisions made while building

Recorded in `specs/tech-stack.md` (decisions log): the baseline is two runs, the template's final gate has no `evidence`, test ids cover features. The plan's open question (a `features` check in `GateEvidence`, or a step of the loop's own) is settled: the check lives in `GateEvidence`, so lessons 13's `rounds_left` stays in one place, and the loop's entry grades the approved tree again because a person's edits at the gate can change it.

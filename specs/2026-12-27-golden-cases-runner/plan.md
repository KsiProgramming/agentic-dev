# Plan: Golden cases and a runner

Read `specs/lessons.md` first (rules 1, 10, 14 and 28). Work on the user's own `agentic-dev` stack: no second stack, cloned database or one-off containers. Real runs use Copilot. This phase has no migration.

## 1. Prove the path on one run

Do this before building on it (lessons 10). Write the results in `findings.md`.

- [x] `create_run_in` and `create_run` (`packages/store/src/agentic_store/runs.py`) take `base_sha: str | None`, stored on the run. Refuse anything that is not a 40-character commit id. `POST /runs` does not change.
- [x] Store test: the run is created with its `base_sha`. Worker test: the first clone gets `at=` that commit, and `_record_base` does not overwrite it.
- [x] `_clone_token` (`packages/worker/src/agentic_worker/main.py`): with the fake GitHub App, return no token for a repo outside `FAKE_ACCOUNT`, so a public repo is cloned anonymously. Test both owners.
- [x] On the dev stack, run "Generate docs" once on `pypa/sampleproject` at `621e4974ca25ce531773def586ba3ed8e736b3fc`, on Copilot, from a throwaway workspace. Check and write down:
  - the real App's installation token can clone a public repo outside the installation; if not, use an anonymous clone there too;
  - what `gate_waiting`, `run_branches.changes` and the run's artifacts hold at the gate;
  - that a cancel at the gate ends the run and pushes nothing.
- [x] Check that Copilot works with `AGENTIC_GITHUB=fake`, `AGENTIC_RUNTIME=claude` and a stored token, which is the CI setup. If it needs a change, make it here, with a test.

## 2. Case format, outcome and judge (pure)

In `packages/engine/src/agentic_engine/golden/`:

- [x] `cases.py`: `GoldenCase` and its `expect` models. Validation: known template, parameters the template accepts, at least one check, `fast` cases also in `full`, and `tests_pass` only on a workflow whose gate has evidence.
- [x] `outcome.py`: `GoldenOutcome`, the plain record a case is judged on: run status, where and why it stopped, changed paths with their status, pages (`path`, links, cited paths and whether each exists), findings without messages, test status, usage and seconds. A part that could not be read says so; it is never an empty list.
- [x] `judge.py`: `judge(case, outcome) -> GoldenResult`, with one line per item (`held` and a reason) and the `score`, `passed`, `failed` and `error` rules from the requirements. An unreadable part fails the checks that need it.
- [x] `report.py`: `GoldenReport` (`kind` `live` or `replay`, commit, provider, model, set, results, pass count, cost), and `regressions(report, baseline)`.
- [x] Export `schemas/golden-case.v1.json` and `schemas/golden-report.v1.json` from `scripts/export_workflow_schema.py`.
- [x] Tests driven by `schemas/fixtures/golden-judge.json`: every check held and not held, line tolerance, a trap hit, a run paused by a breaker, a failed run, an unreadable part, and `min_score` on its boundary.

## 3. The planted repo and the cases

- [ ] Write the planted service outside this repo and show it to the user. Use a fake secret that gitleaks finds and GitHub's push protection does not block. The user creates the repo, or approves its creation.
- [x] Run each scanner on it once for real, and write the expected findings from what the scanners report (lessons 14). Write the agent-review expectations from the planted defects, never from an agent's answer.
- [x] Write the six cases in `evals/generate-docs/cases/` and `evals/audit-codebase/cases/`.
- [x] A set test loads every case, builds its spec, and checks unique ids and that each template has a fast case.

## 4. The runner

In `packages/worker/src/agentic_worker/golden_eval/`, with subcommands `live` and `replay`:

- [x] Move what both evaluations use from `architect_eval` (`connect_copilot`, `connect_claude`, `write_json`, `git_commit`) into a shared module. The Architect evaluation keeps its behaviour and its tests.
- [x] `seed.py`: a workspace `golden-eval-<date>-<id>` with the provider connection, the GitHub installation of the source workspace (the fake one in CI) and a short `sandbox_ttl_s`, so cancelled runs' sandboxes do not pile up.
- [x] `live`: for each case in order, build the spec from the template, `create_run` with `base_sha`, the budget and the provider, enqueue it, and wait until it ends, pauses or times out. Collect the outcome, then `request_cancel` and enqueue. On Ctrl+C or an error, cancel the current run too.
- [x] `collect.py`: read the outcome from the run's events, artifacts and saved branch. Whether a cited path exists is checked against the repo's file list at the pinned commit.
- [x] Print one line per case (`passed 0.92 audit-planted-security $0.04 3m10s`), the items that did not hold, and the run's console link. Exit 1 when a case is `failed` or `error`.
- [x] `--update-baseline` writes `recordings/<case>.json` and `baseline.json` per template. A partial set never replaces other cases' entries.
- [x] `replay --check`: judge every recording again. Exit 1 when a case that passed in the baseline now fails, scores lower, or has no recording.
- [x] Tests on a fake worker: a docs case stopped at its gate, a completed audit, a breaker pause, a timeout, an interrupt, and an assertion that no approval is ever recorded.

## 5. One command

- [x] `docker-compose.yml`: mount `./evals` read-only in the worker.
- [x] `scripts/golden_eval.py fast|full [--cases] [--no-build] [--update-baseline]`:
  - check that the stack is up and that agents run on a real provider, with a clear message if not;
  - rebuild and restart `api` and `worker`. If any run is active, say so and ask first;
  - run the evaluation with `docker compose exec worker`, passing the commit and whether the tree has changes;
  - copy the report out, and write recordings into `evals/` only with `--update-baseline`.
- [x] Without `--connection`, use the workspace's only usable Copilot connection, and ask for the option when there are several.
- [x] Tests for its argument handling and messages, with `docker` stubbed.

## 6. CI

- [x] `ci.yml`, `python` job: `uv run python -m agentic_worker.golden_eval replay --check`, beside the two existing gates.
- [x] `.github/workflows/golden-eval.yml`:
  - `schedule` (once a night) and `workflow_dispatch` (inputs `set`, `cases`);
  - a first step that ends green with a notice when `AGENTIC_EVAL_COPILOT_TOKEN` is missing;
  - the compose stack with `AGENTIC_GITHUB=fake` and `AGENTIC_RUNTIME=claude`, then the same script with `--no-build`;
  - the report as an artifact and a table in the job summary;
  - `permissions: contents: read`, a job timeout, one run at a time, and the token given only to the step that needs it.

## 7. Real runs, baseline and docs

- [ ] Run the fast set, then the full set, on Copilot. Read one docs run and one audit run step by step in the console, including the injection case.
- [ ] Run the agent-review cases three times and set their `min_score`. Commit the baseline and recordings. (Three runs done and `min_score` set; the planted cases' recordings wait for the public repo.)
- [x] Show that the set detects a worse template: weaken the security review's instructions locally, run `audit-planted-security`, see its score drop, and revert.
- [x] `findings.md`: the score table, cost and time per case, the runs read, the variation seen, and follow-ups for the templates.
- [x] `docs/operations/golden-cases.md`: run it, read a report, add a case, update the baseline, and what a red night means.
- [x] tech-stack: "Golden cases (17.1, API contract)", the Testing line, the pointers in "Architect evaluation", and decisions-log rows. Add a lesson if a real run goes wrong in a way the tests missed.
- [x] roadmap: link this plan in the 17.1 row. `CHANGELOG.md`: an entry under `[Unreleased]`.

## Changes made while building

- The planted service is written and was scanned and run from a temporary copy; it is not on GitHub until the user approves. The full set and the planted cases' baselines wait for it.
- `expect.ends` is required.
- Replay is stricter than planned: it also fails a case with no recording, a stale one (the recording carries `repo`, `sha`, `parameters` and `input`) or no baseline entry.
- A trap holds only when a check of its category ran and none failed; a docs run whose pages name nothing fails.
- `audit-sampleproject` has no dependency trap (the repo has no lockfile, so osv is skipped), and its security trap covers `src/**` only (its publish workflow has a real high finding).
- The docs cases also expect the module pages in `files`.
- The runner deletes its copy of the Copilot connection when it ends.
- The restart question counts end of file as "no".

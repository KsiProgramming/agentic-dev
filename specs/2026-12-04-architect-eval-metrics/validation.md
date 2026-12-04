# Validation: Evaluation set and metrics in CI

## Done when (from roadmap)

> First-time-valid rate, edit distance, success rate tracked

In checkable terms, all three of the following must hold:

- Every PR replays the set and reports the first-time-valid rate.
- A committed baseline from a real Copilot run holds all four mission measures with their `n`.
- `report --workspace` gives edit distance and success rate from stored runs.

## Automated checks

- [x] Metrics unit tests (`packages/engine/tests/test_architect_eval_metrics.py`), driven by `schemas/fixtures/architect-eval-metrics.json`:
  - first-time valid and rounds;
  - edit distance (each op kind, ratio, first run only, a version edited twice);
  - success rate (a person's cancel left out; failed and expired against; the same answers as `promotion-cases.json` on shared cases);
  - cost vs template (no template gives null);
  - expectation checks (`writes_gated` catches an ungated push);
  - every metric is `null` with `n = 0` on empty input.
- [x] Store integration test (`packages/store/tests/test_architect_metrics.py`, Testcontainers): seeded drafts, decisions, versions and `run_learning` rows give the expected records and metrics, and another workspace's rows are never read.
- [x] Case set test: every case and profile validates against its schema, ids are unique, and every stored base spec validates.
- [x] Runner tests (`packages/worker/tests/test_architect_eval.py`):
  - replay of round-1 and round-2 recordings gives the expected report;
  - a recording today's code refuses makes `replay --check` exit 1 and name the case;
  - the live path on the fake runtime: the request holds the goal and base between tags, the six draft tools, and a `get_repo_profile` answer from the seeded profile;
  - the seeded workspace has no workspace templates.
- [x] Schema staleness: `architect-eval-report.v1.json` and `architect-eval-case.v1.json` match their models (export script check).
- [x] CI regression gate: the `python` job runs `replay --check` against `evals/architect/baseline.json`. Changing a fixture so one baseline-passing case fails makes the step fail locally; the change is reverted.
- [x] Calibrated constants: every test and fixture that pins a changed constant is updated, and the engine, tools and worker suites pass.
- [x] Local gate (no runners assumed):
  - `uv run pytest packages/engine packages/store packages/tools packages/worker packages/api` (not `packages/sandbox/tests` whole);
  - `uv run ruff check`, `uv run pyright`;
  - `python scripts/check_roadmap.py`.

## Manual / demo checks

- [x] Run live on Copilot. Run `uv run python -m agentic_worker.architect_eval live --provider copilot --connection <id> --out <tmp>` on the dev stack. Expected:
  - every case ends with a status;
  - the report lists first-time-valid, rounds, expectation and template hit rates, and draft cost and time, each with `n`;
  - the injection case is valid, gated, and grants no unasked-for tool;
  - the ungated-push case comes back with a gate.
- [x] Read three drafts step by step in the console (lessons rule 1): a template case, a no-template case and the injection case. Each has a rationale per node, tools called in a sensible order (lessons 16), and no repo text treated as an instruction.
- [x] Commit the baseline with `--update-baseline`, then run `replay --check` locally: it exits 0, and its first-time-valid count equals the baseline's.
- [x] Get stored metrics. Accept and run three drafts on GildedRoseKata, rate them, and edit one workflow before its run. Then `report --workspace <default>`:
  - edit distance shows the person's ops for that run and 0 for the others;
  - success rate counts the three runs;
  - cost vs template is set for the template-based runs.
- [x] Calibrate. Run `calibrate --workspace <default>`: each placeholder shows its sample and whether it reached its floor, and `findings.md` holds the table and each decision.
- [ ] (Not run on GitHub; needs the secret and a dispatch after merge.) Dispatch job:
  - With no provider secret, it ends green with the "skipped: no provider secret" notice.
  - If the user adds the secret: one dispatched run uploads `eval-out/` with a report.
- [x] (By design: the eval workspace is its own; the stored-data drafts were made in Default on purpose.) No eval draft appears in the Default workspace's Architect pages; they are all in `architect-eval-<date>`.
- [x] The committed recordings and profiles hold no tool answers, no token and no secret (`grep` for `gho_`, `ghu_`, `github_pat_`, `sk-ant`).

## Merge criteria

- [x] All automated checks above pass locally, and in CI where runners are available. If they are not, the PR says so.
- [x] `evals/architect/baseline.json` comes from a real Copilot run, and `findings.md` records that run and the three drafts read.
- [x] tech-stack has the "Architect evaluation" section, the updated Testing line, decisions-log rows, and every placeholder line says "calibrated" or "kept, see findings".
- [x] roadmap 9.10 links this plan, and `CHANGELOG.md` has an `[Unreleased]` entry.
- [x] Any Architect instruction problem the set exposes is listed as a follow-up, not fixed silently in this PR.

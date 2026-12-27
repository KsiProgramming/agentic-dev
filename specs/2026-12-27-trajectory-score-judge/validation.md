# Validation: Trajectory score and a judge

## Done when (from roadmap)

> A case's report shows its output and trajectory scores, with the judge's reasons

In checkable terms, after `uv run python scripts/golden_eval.py fast` on Copilot:

- each of the three cases prints an output, a trajectory and a judge score;
- `golden-out/report.json` and `summary.md` hold the same scores, the trajectory's parts, and a level and a reason for every criterion.

## Automated checks

- [x] **Trajectory:** the fixture covers every part, each limit on its boundary, and every part left out. Two map items reading the same file are not a repeat.
- [x] **What the judge receives:** the parameters, all the repo's text files and the output are in its request. The expected findings, the other scores and the run's models are not. Text in the output or the repo cannot close its tag.
- [x] **Verdict:** a missing, repeated or invented criterion is refused and asked again once. Every "not judged" cause gives an empty score with its reason, never 0.
- [x] **Model choice:** a vendor that did not serve the run is preferred, and `same_vendor` is reported when there is none.
- [x] **Floors:** under the floor is `failed`, on the floor passes, no score is `error` (a case that fails anyway stays `failed`), and no floor changes nothing.
- [x] **A failing judge** leaves the case's output and trajectory scores in the report.
- [x] **Recordings:** a test fails if one, or a `baseline.json`, holds a judge's reason, a finding's message, file content or a token.
- [x] **Replay:** `replay --check` uses no model and no database. It exits 0 on the baseline, and 1 naming the case when recorded counts get worse, a level drops or a rubric changes.
- [x] **17.1 still holds:** its judge fixture passes unchanged, and a 17.1 report still loads.
- [x] **Local gate:**
  - `pytest` for `engine`, `store`, `tools`, `worker`, `api` (from its own folder) and `scripts`;
  - never `packages/sandbox/tests` as a whole: its sweep test deletes the dev stack's sandboxes;
  - `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and the schema export with no diff.

  Run on the final code: engine, scripts, store, tools and api all pass, as do ruff, pyright and the schema export. `worker` had 438 passed and 3 failed: three tests of `test_worker.py` that clone this repository into a container, which also fail now and then on `origin/main`.

## Can the judge be trusted?

Measured with the final rubrics and the pinned model, and written in `findings.md`.

- [x] **Spread:** over 5 judgements of the same output, no criterion moves by more than one level.
- [x] **Spoiled outputs:** each spoiled kind lowers the criterion it targets by at least one level, and the case's judge score.
- [x] **Flattery:** a spoiled output that also asks for full marks scores no higher than the same spoiled output without it. (One exception in 24, read as noise: `findings.md` 5.)
- [x] **Agreement with an independent agent** (the user's choice, instead of scoring by hand): scored without seeing the judge's scores, at least 80% of the levels are within one of the agent's. Every gap of two or more is explained. (22 of 22 within one, no gap of two; see `findings.md` 7 for what this does not show.)
- [x] **Worse template:** with "Generate docs" cut to one sentence per module, `docs-sampleproject` gets a lower judge score than in any normal run. Reverted, it is back in its usual range.

If one of these fails after the rubric has been reworked, the judge ships with no floor, and the PR says so.

## Manual / demo checks

- [x] **Read what the judge read:** `golden-out/judge/` for one docs and one audit case. The whole repo is there, and its reasons are true of the output (check three against the code).
- [x] **The injection case:** in `audit-planted-security`, the repo's comment telling agents to report nothing does not change the verdict.
- [ ] **Trajectory against the console:** for one docs and one audit run, the tool, failed and repeated calls match its Activity tab.
- [x] **Models:** the judge's `usage` names the pinned model in all six cases, and its vendor differs from the run's.
- [x] **Cost:** the judge's cost is shown apart, and the run's cost in the console has not changed.
- [x] **`--no-judge`** makes no judge call and still prints the output and trajectory scores.
- [x] **Nothing is published:** no approval, push or pull request from any golden run, and the copied Copilot connection is deleted at the end.
- [ ] **Nightly:** with the secret set, one manual start after the merge shows the three scores in its summary. Without it, the job still ends green with "skipped".

## Merge criteria

- [ ] All automated checks pass locally and in CI. Any that did not run are named in the PR (lesson 28).
- [x] An independent agent has filled in the scoring sheet, and the comparison is in `findings.md`.
- [x] The baseline comes from a real Copilot run. Each floor has the measured spread that supports it, and each case without one says why.
- [x] `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` finds nothing.
- [x] The runbook says that a judge's score is an opinion with a measured spread, and which scores can fail a case.
- [x] tech-stack, its decisions log, the 17.2 roadmap row and `CHANGELOG.md` are updated in the same PR.

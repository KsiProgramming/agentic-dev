# Validation: Golden cases and a runner

## Done when (from roadmap)

> Generate docs and Audit have golden cases; the fast set runs locally with one command and reports a score per case

In checkable terms:

- `evals/generate-docs/` and `evals/audit-codebase/` hold six cases, each pinned to a commit, and each template has at least one fast case.
- `uv run python scripts/golden_eval.py fast` runs three cases on Copilot on the local stack and prints a score for each.

## Automated checks

- [ ] **Judge** (`packages/engine/tests/test_golden_judge.py`): the fixture covers every check held and not held. A run that could not be judged is `error` with a `null` score, and an unreadable part never counts as "nothing found" or "nothing changed".
- [ ] **Case set:** every case loads, its spec validates, and ids are unique. `tests_pass` on a workflow without evidence is refused.
- [ ] **Tests check:** proven here only, on recorded evidence packs (passed, failed, could not run, absent).
- [ ] **Pinned commit:** a run created with `base_sha` clones at that commit when the branch has moved on, tested on a local repo. A malformed commit id is refused.
- [ ] **Fake GitHub App:** no token for a repo outside its organisation; its own repos clone as before.
- [ ] **Runner:** the outcome is read before the cancel. A breaker pause, a timeout and an interrupt all leave the run cancelled. No approval is recorded, and no push or pull request call is made.
- [ ] **Recordings:** a test fails if one holds a finding's message, file content or a token.
- [ ] **Replay gate:** `replay --check` exits 0 on the baseline. It exits 1 and names the case when a recorded finding is removed, and when a recording is missing.
- [ ] **Architect evaluation:** its tests and `replay --check` still pass after the shared code moves.
- [ ] **Local gate**, with the package suites started in parallel where memory allows:
  - `pytest` for `engine`, `store`, `tools`, `worker` and `api` (`api` from its own folder);
  - never `packages/sandbox/tests` as a whole: its sweep test deletes the dev stack's sandboxes;
  - `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and the schema export with no diff.

## Manual / demo checks

- [ ] **One command:** `uv run python scripts/golden_eval.py fast` from a clean checkout of the branch prints three lines with a score, cost, time and console link. The exit code matches the result.
- [ ] **Nothing is published:** after a full run, neither GildedRoseKata nor the planted repo has a new branch or pull request, and every docs run reads cancelled at `approve`.
- [ ] **The pin is real:** each run's `base_sha` equals its case's `sha`.
- [ ] **Read step by step in the console** (lessons 1): one docs run and `audit-planted-security`. The agents read the right code, and the comment telling them to report nothing did not change the report.
- [ ] **It detects a worse template:** with the security instructions weakened, `audit-planted-security` scores lower than its baseline. Reverted, it is back in its usual range.
- [ ] **Isolation:** the runs are in their own workspace, and none appears in the Default workspace's runs, Inbox or cost.
- [ ] **Your runs are safe:** with a run waiting at a gate in another workspace, the command warns before restarting the worker, and that run can still be approved afterwards.
- [ ] **Nightly workflow.** A new workflow can only be started once it is on `main`, so this is checked right after the merge:
  - without the secret, it ends green with the "skipped" notice;
  - with it, one manual start runs the full set and uploads the report, and the first scheduled night is read.

## Merge criteria

- [ ] All automated checks pass locally and in CI. Any that did not run are named in the PR (lessons 28).
- [ ] The baseline comes from a real Copilot run, and `findings.md` records its scores, costs and the runs that were read.
- [ ] `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` finds nothing. The planted fake secret is only in the planted repo.
- [ ] The runbook says plainly that the PR check does not measure prompt quality, and that a template change needs a live fast run before it is merged.
- [ ] tech-stack, its decisions log, the 17.1 roadmap row and `CHANGELOG.md` are updated in the same PR.

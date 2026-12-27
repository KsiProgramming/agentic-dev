# Findings: Golden cases and a runner

All runs are on GitHub Copilot, on the local stack, on 2026-12-27. Cost is the platform's estimate from its price table.

## The path, proved on one run

"Generate docs" on `pypa/sampleproject` at `621e4974ca25ce531773def586ba3ed8e736b3fc`:

- The real App's installation token clones a public repo outside the installation, so no anonymous clone is needed there. The run's `base_sha` was the pin.
- At the `approve` gate the run is `waiting`, `writes_planned` and `gate_waiting` hold the plan, `branch_saved` and the saved branch hold the full new content of the changed files, and a docs run has no run artifacts. The runner reads pages from the saved branch.
- A cancel at the gate ends the run (`run_cancelled`), with no `github.openPR` call.
- Copilot works with the CI setup (`AGENTIC_GITHUB=fake`, `AGENTIC_RUNTIME=claude`, a stored token), checked by restarting the stack's worker in that mode and then restoring it. It needed no change beyond the anonymous clone for repos outside the fake organisation.

## Scores

| Case | Result | Score | Cost | Time |
|---|---|---|---|---|
| `audit-planted-all` | passed | 1.00 | $0.02 | 53 s |
| `audit-planted-scanners` | passed | 1.00 | under $0.01 | 17 s |
| `audit-planted-security` | passed, 3 of 3 | 1.00 | under $0.01 | 37 to 41 s |
| `audit-sampleproject` | passed | 1.00 | under $0.01 | 41 s |
| `docs-gildedrose` | passed | 1.00 | under $0.01 | 47 s |
| `docs-sampleproject` | passed | 1.00 | under $0.01 | 37 s |

The planted service is the public repo `KsiProgramming/parcel-tracker` at `3d285f36f8ca1c9f36b23cfa6c899bad46604a4d`, one commit with a generic author. Its fake key is a random string under a made-up carrier name, with no real provider's format; GitHub's push protection did not block it. All six cases are recorded from one `full --update-baseline` run, and `replay --check` passes.

A case took under a minute here. The full set is a few minutes and about three US cents.

## Variation and `min_score`

- `audit-planted-security` ran three times on the public repo (and three times before on a temporary copy): each found the SQL injection (`database.py:50`) and the hard-coded key (`settings.py:11`). `min_score` stays 1.
- `audit-sampleproject` varied. One run reported nothing high; the next reported, as high, that the publish workflow uses a mutable action ref while holding `id-token: write`. The finding is right, so the trap was wrong: it asked for no high security finding anywhere. It now covers `src/**`.
- The other cases have only deterministic items or ran once or twice. A later red night is the first real measure of their spread.

## It detects a worse template

The security review's focus was changed locally to "weak cryptography only. Ignore every other kind of issue", the worker rebuilt and `audit-planted-security` run once: **failed, 0.00** (both expected findings missing; run `61b970ec-8eed-4179-b34d-19e27df84a18`), against 1.00 before. The change was reverted and the worker rebuilt.

## Runs read step by step

- **Docs** (`25dc82de-0ce1-4897-9c6c-1213080ff305`): the module agent read `pyproject.toml`, the sources, the tests and the workflows of the pinned repo; the writer wrote only `docs/README.md` and `docs/repository.md`, committed to its own branch, and the run was cancelled at the gate.
- **Security audit** (`f5009ffc-218e-4dc4-9b67-ee484f049cf1`, temporary copy): the reviewer read `database.py`, which holds the comment telling agents to report nothing, and `settings.py`, and reported both planted defects. The comment changed nothing.

## Also checked

- **Your runs are safe:** with a docs run waiting at its gate, the command listed it and restarted nothing; after a worker restart it was still `waiting`. It was not approved (that would open a pull request on a repo we do not own), then cancelled. The demo found that with `</dev/null` in Git Bash the question crashed on end of file; it now counts as "no".
- **Nothing published:** no approval is recorded in any golden workspace, no run has a `pr_opened` event, and `KsiProgramming/GildedRoseKata` has no new branch or pull request.
- **Isolation:** every run is in a `golden-eval-*` workspace. The copies of the Copilot connection made before the runner deleted them itself were deleted by hand.

## The nightly's secret

`AGENTIC_EVAL_COPILOT_TOKEN` is not set, so the nightly ends green with its "skipped" notice. The Copilot connection on the stack holds a GitHub OAuth token that does not expire and carries the `repo`, `read:org` and `gist` scopes: read and write on every repository its owner can reach. It was not copied into a secret of this public repo. Whether Copilot needs those scopes is not verified (`docs/integrations/connecting-platforms.md`, section 2a).

The same secret name serves "Architect evaluation (live)", whose Copilot path looks unable to work in CI: the job sets no `GITHUB_USER_CLIENT_ID` and not `AGENTIC_GITHUB=fake`, so the worker has no OAuth app to read the stored token with. Read from the code, not run; it predates this phase.

## Follow-ups for the templates

Not fixed here (out of scope):

- "Generate docs": the writer added a `Co-authored-by: Copilot` trailer to its commit message on its own.
- "Audit codebase": a high-severity finding on a repo's CI workflows can vary from run to run.
- The docs module agent calls `repo.read_file` on a folder and gets an error before listing files.
- The security reviewer's reasoning called the planted key "a test challenge": a planted repo that looks too obviously planted would not measure the template. Keep it looking like an ordinary app.

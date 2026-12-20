# Validation: Run record in the repo

## Done when (from roadmap)

> An opted-in run's gate lists the record's push apart from the PR; once approved, the record is on the orphan branch, readable by someone with no access to the platform

## Automated checks

- [ ] **Record builder:**
  - schema round-trip on the three fixtures
  - no `prompts` and no approvers' comments unless `include_prompts`
  - active time kept apart from waiting time
  - caps hit set `truncated`
  - `summary.md` escapes agent-written strings: a commit subject holding `[x](http://…)` or `<img>` renders as text
- [ ] **Secret scan:** a fixture run whose input, an agent's output and a commit subject hold fake GitHub, Anthropic and AWS tokens. Assert that the built record, the plan's preview and the pushed files contain `[REDACTED:…]` and none of the tokens. Assert also that the installation token appears in no event or log of the push.
- [ ] **Push** (local bare repo):
  - the first push creates an orphan root (no parent), and `git merge-base` with `main` fails
  - two concurrent pushes both land, with no force
  - a retried call pushes nothing (`already_recorded`)
  - a refusing `pre-receive` hook gives `push_refused`
- [ ] **Engine** (fake stack):
  - the PR gate's `writes_planned` holds `open_pr` and `push_record` (`optional: true`)
  - approving without `approve_writes` opens the PR and logs `run_record_skipped` (`not_approved`)
  - approving with it logs `run_record_pushed`, and the record holds the PR URL
  - the plan check reads "as planned" with a gate edit (lessons 22)
  - an Audit run gets `run_record.gate`: approve pushes, reject ends `completed`, expiry ends `completed`, and another gate still cancels on expiry
  - a refused push ends the run `completed` with `run_record_failed`
  - a restart between the plan and the push pushes once
  - the record step's tool call receives what the test expects (lessons 1)
- [ ] **API** (from `packages/api`):
  - `GET`/`PUT /workspaces/{id}/run-record` and its audit row
  - the spec override resolved and frozen at creation and at rerun
  - `approve_writes` errors: `unknown_write`, `write_not_optional` and `approve_writes_with_reject`
  - `run_record` on `GET /runs` and `GET /runs/{id}`
  - audit rows `run_record.pushed`, `run_record.skipped` and `run_record.failed`, with no content in `details`
- [ ] **Migration** `0059_run_record`: upgrade and downgrade, tested on a clone of the DB.
- [ ] **Events:** `event-types.test.ts` passes with the three new types.
- [ ] **Web:**
  - Vitest for the gate's record item (starts unchecked, sends `approve_writes` only when ticked, the preview rendered as sanitised Markdown, the public-repo warning)
  - Vitest for the Settings section and the builder fields
  - Vitest for the console's pushed, skipped and failed states
  - Playwright: approve a PR gate without the record, and the run shows "Run record not pushed"
  - axe and layout screenshots at 375, 768 and 1440 px, light and dark
- [ ] **Repo checks:**
  - `uv run ruff check`, `uv run ruff format --check` and pyright
  - each package's tests
  - `cd web && pnpm lint && pnpm typecheck && pnpm test && pnpm test:e2e`
  - `scripts/check_roadmap.py`

## Manual / demo checks

- [ ] **Real Copilot run.**
  1. Turn on run records for the workspace, without prompts.
  2. Start "Build from a spec file" on a test repo with Copilot.
  3. At the PR gate, check that the record is listed as its own item, unchecked, with a preview of `summary.md`.
  4. Tick it and approve.
  5. Read the run step by step in the console: the record step's Output links to `summary.md`.
- [ ] **Outsider check.** On a fresh clone, with no platform access:
  ```bash
  git fetch origin agentic/runs/v1
  git log --format='%h %s%n%(trailers)' FETCH_HEAD          # one commit per run, with Agentic-Run
  git merge-base FETCH_HEAD origin/main || echo "no shared history"
  git show FETCH_HEAD:runs/<run-id>/summary.md
  ```
  Expected:
  - the `Agentic-Run` of the PR's commits leads to `runs/<run-id>/`
  - `summary.md` names the workflow, repo, steps, gates and PR, and reads well on GitHub's web view
  - no secret, name or email appears anywhere
- [ ] **Left unticked.** A second run approved without the record pushes nothing to the branch, and its console says "not pushed (not approved)".
- [ ] **Audit run.** An opted-in Audit run stops at "Push the run record?". Approving pushes the record. A third run that is rejected ends `completed` with "run record not pushed".
- [ ] **Branch protection.** Add a ruleset on the test repo that blocks `agentic/**`. The run still ends `completed`, the console shows the failure reason, and the audit log has `run_record.failed`.
- [ ] **UI look.** Check the gate item, the Settings section and the console states at 375 and 1440 px, in light and dark.

## Merge criteria

- [ ] All automated checks above pass in CI.
- [ ] The real Copilot run, the outsider check (with its `git` output) and the branch-protection check are reported in the PR.
- [ ] tech-stack has the "Run record" section, the `push_record` plan, the expiry exception, the audit rows and the decisions-log rows, and names the redaction module `agentic_secrets.patterns`. `docs/integrations/run-records.md` and the security model are updated. Roadmap row 14.5 links the plan. `CHANGELOG.md` has an entry under `[Unreleased]`.
- [ ] Approving a PR gate never pushes a record unless the record item was ticked. There is a test for it, and the real run shows it.
- [ ] No secret, token, name or email is in a record, an event, an audit row or a log.

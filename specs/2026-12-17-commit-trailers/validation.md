# Validation: Commit trailers

## Done when (from roadmap)

> `git log --format='%(trailers)'` on a platform PR's commits names the run, workflow version and node, and `⌘K` opens the run from its trailer id

## Automated checks

- [ ] **Helper unit tests** (`agentic_sandbox.provenance`):
  - each workflow ref form (`<id>@v<n>`, `<id>@template`, `inline`)
  - invalid values are refused
  - `Agentic-*` lines are removed from the agent's message in any case
  - a message that already ends in trailers
  - the output parses with `git interpret-trailers --parse`
- [ ] **Writer commit:** a `repo.commit` test checks that the commit carries `Agentic-Run`, `Agentic-Workflow` and `Agentic-Node` with the writer key. A message holding `Agentic-Run: <other uuid>` keeps only the platform's value. The tool's reply to the agent is unchanged.
- [ ] **Gate edits and merges:** `test_review.py` and `test_integrate.py`, each run on its own file (never the whole `packages/sandbox/tests` folder). The gate commit carries the gate's id and `Edited-by: reviewer`. Each merge commit carries the integration key.
- [ ] **End to end on the fake stack:** in an engine or worker run with an orchestrator, a gate with edits and an integration merge, every commit on each `agent/<run>/<key>` branch has all three trailers.
- [ ] **PR body:**
  - `openPR` ends the body with a parseable trailer block listing each node on the branch
  - a body near 65,536 characters is trimmed, and the block survives the trim
  - `plan` and the real call produce the same body (13.8's plan-vs-result check passes)
  - the follow-up comment (7.6) lists its run's trailers
- [ ] **Saved commits and the API:**
  - the Alembic `0056` upgrade and downgrade work
  - `commit_log` round-trips through the store
  - `GET /runs/{id}/changes` returns `commits` (and `null` for an older version)
  - a rerun from a step (12.4) shows the original run's `Agentic-Run` on carried-over commits
- [ ] **Web:**
  - `runIdFromText` unit tests: a trailer line, a whole block, a bare UUID, no match
  - the Commits list renders a subject as text, never HTML
- [ ] **Repo checks:**
  - `uv run ruff check`, `uv run ruff format --check` and pyright
  - the package test suites (`packages/api` tests run from its own directory)
  - `cd web && pnpm lint && pnpm typecheck && pnpm test && pnpm test:e2e`, which includes the axe and layout specs
  - `scripts/check_roadmap.py`

## Manual / demo checks

- [ ] **Real Copilot run.** Start "Build from a spec file" (or "Plan, build and review") on a test repo with Copilot, approve its gates with one edit, and let it open a pull request. Read it step by step in the console (lessons rule 1). Then run:
  ```bash
  git fetch origin <pr-branch> && git log --format='%h %s%n%(trailers)' origin/main..FETCH_HEAD
  ```
  Expected: every commit names `Agentic-Run: <this run>`, `Agentic-Workflow: <id>@v<n>` or `<template>@template`, and an `Agentic-Node`. The edit commit also has `Edited-by: reviewer`, and the integration merges carry the orchestrator's key.
- [ ] **PR page.** The PR body ends with the provenance section and the trailer block. The run link opens the run. No name or email appears anywhere.
- [ ] **`⌘K`.** Paste one `Agentic-Run: …` line copied from the `git log` output into `⌘K`. It opens the run's console. Pasting the whole trailer block does the same.
- [ ] **Console.** In the run's changes sheet, each commit is listed with its SHA, subject and node, and the node links to its step. Check at 375 and 1440 px, in light and dark.
- [ ] **Squash-merge check.** On the test repo, set squash merges to "Pull request title and description", squash-merge the PR, and run `git log -1 --format='%(trailers)' origin/main`. Expected: the run, workflow and nodes are still there. Record in the PR whether GitHub's default commit-list message drops them.

## Merge criteria

- [ ] All automated checks above pass in CI.
- [ ] The real Copilot run and the squash-merge check are reported in the PR, with the `git log` output.
- [ ] tech-stack has the "Commit provenance" section, the changes sheet's Commits list and the decisions log rows. The roadmap row 14.1 links the plan. `CHANGELOG.md` has an entry under `[Unreleased]`.
- [ ] No person's name or email is in any trailer, PR body or comment. No secret or token appears in an event, a commit or a log.
- [ ] An agent cannot set an `Agentic-*` trailer: there is a test for it, and the real run's commits show only the platform's values.

# Plan: Commit trailers

The trailers are added at commit time by one helper (chosen in the interview). The order keeps `main` working after each group: the helper and the commit sites, then the PR body and the follow-up comment, then the saved commit list and the API, then the console and `⌘K`, then the specs and a real run. Read `specs/lessons.md` before group 1: it changes the tools. Never run `packages/sandbox/tests` as a whole folder: its sweep test deletes the dev stack's sandboxes. Run its files one at a time.

## 1. Provenance helper and the writer's commit

- [ ] `agentic_sandbox/provenance.py`:
  - `Provenance(run_id, workflow, node)`, a frozen dataclass with validated values: a UUID, the ref `<id>@v<n>` / `<id>@template` / `inline`, and a node key matching the branch key pattern.
  - `workflow_ref(workflow_id, version, template_id)`.
  - `strip_agentic(message)` removes `Agentic-*` lines, case-insensitive.
  - `with_trailers(message, provenance, extra=())` returns the message with a blank line, then the trailers, in a fixed order.
- [ ] `repo.commit` (`agentic_tools.repo.server`): `_RepoTools` takes a `Provenance` (`None` in tests and read-only servers) and commits `with_trailers(strip_agentic(message), …)`. The text the tool returns to the agent is unchanged.
- [ ] The worker passes the run's `Provenance` wherever it builds writer repo tools: for agents, map items, parallel branches, orchestrator tasks and hub turns. Each passes the writer key it commits under.
- [ ] Tests: unit tests for the helper (each ref form, spoofed lines, a message that already ends in trailers), and a `repo.commit` test that parses the commit with `git interpret-trailers --parse`.

## 2. Gate edits and integration merges

- [ ] `commit_files` (`agentic_sandbox.review`) takes a `Provenance`. `agentic_worker.review` passes the gate's id as the node and keeps `Edited-by: reviewer` as an extra trailer.
- [ ] The three merge scripts in `agentic_sandbox.integrate` take the final merge message from Python, built with `with_trailers` and the orchestrator's integration key.
- [ ] Tests, each file run on its own:
  - `test_review.py` and `test_integrate.py` check the trailers on the gate commit and on each merge commit.
  - A fake-stack engine test: in a run with an orchestrator, a gate with edits and an integration, every commit on `<base>..agent/<run>/<key>` has the three trailers (`git log --format='%(trailers:key=Agentic-Run)'`).

## 3. PR body and the follow-up comment

- [ ] `agentic_sandbox.provenance.branch_trailers(sandbox, base, branch)` returns the distinct `Agentic-Node` values on the branch's commits. It reads git only.
- [ ] `github.openPR` (`agentic_tools.github.server`):
  - It builds `provenance_section(run, url, workflow_ref, nodes)`: a short readable paragraph, then the trailer block (one `Agentic-Node` per node).
  - It appends that section to the body, trimming the given body so the whole stays within 65,536 characters.
  - It uses the same body in the `plan` mode (13.8) and for the real call, so the plan and the result match.
- [ ] `review_reply` (7.6) lists the pushed commits' trailers under its fixed line. The text is still the platform's, and a step run again still finds it by the run's id.
- [ ] Tests: the body ends with a block that `git interpret-trailers --parse` reads; a long body is trimmed; plan and result match (13.8's comparison); the follow-up comment lists the trailers.

## 4. Saved commit list and the API

- [ ] Alembic `0056_branch_commit_log`: a nullable JSON column `run_branches.commit_log`. Versions saved before it have none.
- [ ] The sandbox reads `git log <base>..<tip>` with a NUL-separated format (sha, subject, `%(trailers:key=Agentic-Run,key=Agentic-Workflow,key=Agentic-Node,key=Edited-by,unfold)`). It keeps at most 50 commits, newest first, with subjects cut at 200 characters. It reads them in the same pass as `branch_file_changes`, and `SandboxBranchSaver` stores them with the version.
- [ ] `agentic_store.branches`: `save_branch` and `saved_changes` carry `commit_log`.
- [ ] `GET /runs/{id}/changes`: each version gains `commits: [{sha, subject, trailers: [{key, value}]}]`, and `null` for a version saved before 14.1. The models and OpenAPI are updated, and the web client types are regenerated.
- [ ] Tests:
  - store round-trip
  - API shape, including a version from before 14.1
  - a version restored by a rerun from a step (12.4) keeps the original run's `Agentic-Run`

## 5. Console and `⌘K`

- [ ] Changes sheet (`RunChangesSheet`), a Commits list under the branch line:
  - one row per commit: the SHA as an `IdChip`, the subject as text, and the node from `Agentic-Node` linking to its step (`?step=`)
  - an `Agentic-Run` that is not this run shows "from run <IdChip href>"
  - `Edited-by` shows as "Edited at the gate"
  - the trailers themselves are in a collapsible row, in mono
- [ ] The Commits list has loading, empty ("No commits saved for this version.") and error (Retry) states. It reuses the sheet's fetch.
- [ ] Command palette: `runIdFromText` (in `@/runs/`) finds the first `Agentic-Run: <uuid>` line, or a bare UUID, in the query. A match opens that run through the existing full-id path.
- [ ] Vitest for the parser and the Commits list.
- [ ] A Playwright check that pastes a trailer block into `⌘K` and lands on the run.
- [ ] axe and layout screenshots of the sheet at 375 and 1440 px, light and dark.

## 6. Specs, docs and a real run

- [ ] `specs/tech-stack.md`:
  - a "Commit provenance (14.1, API contract)" section: the trailer keys and formats, the commit sites, the spoofing rule, the PR body block, the follow-up comment and `commit_log`
  - the changes sheet's Commits list under Run console
  - decisions log rows: commit time vs. publish time; ids only, with the names opt-in deferred; message composed in Python
- [ ] `specs/roadmap.md`: a plan link on 14.1. `CHANGELOG.md`: an entry under `[Unreleased]`.
- [ ] `docs/`: one paragraph on reading the trailers, and on choosing "Pull request title and description" for squash merges.
- [ ] `specs/lessons.md`: add an entry only if the real run finds something the tests missed.
- [ ] A real Copilot run on a test repo, read step by step in the console, followed by the squash-merge check (see validation.md).

# Commit trailers

Roadmap phase: 14.1
Branch: plan/14.1-commit-trailers

## Context

Milestone 9 is done, and the roadmap's "Next up" line moves to Milestone 14 (Provenance and understanding). Once a pull request is merged, the only link from its code back to the run that wrote it is in our database. 14.1 keeps that link in git itself, so it survives a merge and can be read by anyone with the repo. This serves mission principle 6 (Transparency) and "Traceable delivery".

**What exists.** Every platform commit is made in the sandbox as the anonymous agent identity `agentic-dev agent <agent@agentic-dev.invalid>` (`AGENT_IDENTITY`, `agentic_sandbox.worktree`). The platform makes three kinds of commit:

| Kind | Where | Message today |
|---|---|---|
| A writer's commit | `repo.commit` (`agentic_tools.repo.server`) | the agent's text |
| An approver's edits at a gate (3.6) | `commit_files` (`agentic_sandbox.review`), called by `agentic_worker.review` | `Edit at gate <id>` plus `Edited-by: reviewer` |
| An integration merge (6.3) | the three scripts in `agentic_sandbox.integrate` | a fixed merge message |

The `wip/` snapshots (12.3) and the scaffold commit of a new repo (1.12, made by GitHub) are never part of a pull request.

A run knows its workflow as either `(workflow_id, workflow_version)` (a stored workflow, 5.7) or a `template_id`. `github.openPR` sends the body a template gives it (13.13). A 7.6 follow-up posts one fixed comment (`review_reply`). `⌘K` already opens a run from its full id. Saved branches (12.2) record only a commit *count* per version.

**Depends on.** 12.2 and 12.3 (saved branches and the changes sheet), 13.8 (the plan of `openPR` shown at the gate) and 7.6 (follow-ups). All are done.

**Unblocks.**
- 14.2 (why beside the diff) and 14.5 (run record in the repo) read these trailers.
- 19.2's `Agentic-Change-Set` trailer is added through the same helper.

## Scope

### In scope

**Trailers on every platform commit:**
- Every commit the platform makes on an `agent/` branch ends with three trailers: `Agentic-Run: <run uuid>`, `Agentic-Workflow: <ref>` and `Agentic-Node: <key>`. They hold ids only.
- `<ref>` is `<workflow_id>@v<version>` for a stored workflow, `<template_id>@template` for a built-in template, and `inline` for a spec posted directly to the API.
- `<key>` depends on the commit:
  - a writer's commit: the writer key, the same key as in its branch `agent/<run>/<key>`
  - a gate's edit commit: the gate's id, beside the existing `Edited-by: reviewer`
  - an integration merge: the orchestrator's integration key
- The trailers are added at commit time by one provenance helper, so no SHA changes after the commit.

**Spoofing guard.** Lines that start with `Agentic-` (case-insensitive) are removed from an agent's commit message before the platform's trailers are added. An agent cannot claim another run, workflow or node.

**PR body:**
- `github.openPR` appends a short provenance section to the body it was given. The section names the run (linked when `WEB_BASE_URL` is set), the workflow ref and the nodes whose commits the branch holds.
- The body ends with a trailer block: one `Agentic-Run`, one `Agentic-Workflow`, and one `Agentic-Node` line per node. A squash merge that uses "Pull request title and description" therefore keeps them.
- The body is trimmed so the whole text stays within 65,536 characters.
- The `plan` mode (13.8) shows the final body, so the gate shows exactly what will be posted.

**Follow-ups (7.6).** The fixed comment a follow-up posts when it pushes onto a pull request also lists the trailers of the pushed commits: its own run, workflow and nodes.

**Console: commits with their trailers:**
- Each saved branch version (12.2) also records its commits at save time: up to 50, newest first, each with its SHA, its subject (first line, at most 200 characters) and its `Agentic-*` and `Edited-by` trailers. This adds a `run_branches.commit_log` column (Alembic `0056`).
- `GET /runs/{id}/changes` returns this list for each version.
- The changes sheet (12.3) shows a Commits list:
  - the SHA as an `IdChip`
  - the subject as plain text (it is agent output, rule 11)
  - the node from `Agentic-Node`, linking to its step
  - a commit whose `Agentic-Run` names another run (carried over by a rerun from a step, 12.4) links to that run
- The list has loading, empty and error states.

**`⌘K`.** Pasting a trailer line (`Agentic-Run: <uuid>`) or a whole trailer block finds the first run id in it and opens that run.

**No names or emails.**
- The commit author stays the anonymous agent identity.
- No person's name or email appears in a commit, a trailer or the PR body.
- The workspace opt-in to publish names waits for users and sign-in (`ideas.md`), and tech-stack records it as deferred.

**Specs.**
- tech-stack: a "Commit provenance (14.1, API contract)" section and rows in the decisions log.
- roadmap: a plan link on row 14.1.
- `CHANGELOG.md`: an entry.

### Out of scope

- A workspace opt-in to a named commit author or to people's names. This waits for users and sign-in, and governance (20.3) may own it.
- Rewriting a follow-up's PR body to add its run. Only the comment lists its trailers; see Open questions.
- Linking a hunk to the turn that wrote it. That is 14.2, and it may add a turn trailer later.
- A run record on an orphan branch (14.5) and the change-set trailer (19.2).
- Trailers on the `wip/` snapshots and on a new repo's scaffold commit, which never reach a pull request.
- Signing commits (GPG or SSH) or GitHub "Verified" badges.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| When trailers are added | At commit time, through one provenance helper used by every commit site (chosen in the interview) | Rewriting at publish time would change SHAs after the gate. The evidence pack (13.3), the saved bundles (12.2) and 13.8's planned tip would then no longer match what was pushed. |
| How they are written | The helper composes the message text in Python: the agent's text with `Agentic-*` lines removed, a blank line, then the trailers. Commit and merge scripts get the final message. | One path for commits and merges (`git merge` has no `--trailer`). It does not depend on the sandbox image's git version. Tests check the result with `git interpret-trailers --parse`. |
| What a trailer holds | Ids only: the run UUID, the workflow ref and the node key | Principle 5: nothing an agent writes ends up in a trailer. 14.1's row: no name or email unless opted in. |
| Workflow ref for runs with no stored version | `<template_id>@template`, or `inline` | The trailer always parses and always says where the flow came from. A template's code version is the platform's. |
| Node on a gate's edit and a merge | The gate's id, and the orchestrator's integration key | The node that made the commit, which is also what the step list shows. |
| Spoofed trailers | Removed from the agent's message | Safe by construction (principle 2). The platform's trailers are the only `Agentic-*` lines in a commit. |
| Opt-in for names | Deferred to users and sign-in | There is no person to name yet: approvals are made by the workspace (roadmap note on phases that name a person). |
| Squash merges | The PR body ends with the trailer block | GitHub's "Pull request title and description" squash keeps the body, and therefore the trailers. Its default commit-list message does not; see Open questions. |
| Console data | Commit list stored at save time in `run_branches.commit_log` | It is shown after the sandbox and the bundle are gone, as 12.3's changes are. |

## Open questions

- **Squash merges.** GitHub's default squash message (the list of commit messages) does not keep trailers. Should the docs tell teams to use "Pull request title and description"? The plan documents it in `docs/` and confirms it in the squash-merge check.
- **Follow-up PR bodies.** Should a follow-up (7.6) also add its `Agentic-Run` to the PR body? Otherwise a squash merge of a PR that had follow-ups names only the first run. It is left out here, because editing the PR body is another write behind the gate.

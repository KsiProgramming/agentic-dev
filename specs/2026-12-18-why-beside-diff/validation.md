# Validation: Why beside the diff

## Done when (from roadmap)

> An approver opens the turn behind any hunk from the review without leaving it

## Automated checks

- [ ] **Engine replay** (`packages/engine/tests/test_provenance_lines.py`):
  - one write;
  - two writes to one file (the second wins its lines, and the first is listed in `touched`);
  - a write that rewrites a file wholesale;
  - a write later reverted, so its lines are not in the diff and not attributed;
  - a loop's two passes on one writer;
  - an orchestrator's two tasks merged, plus a line only the merge made (`merge`);
  - a `start_from` writer;
  - an approver's edit in an earlier pass (`gate_edit`);
  - a line no call explains (`unrecorded`);
  - a failed write (`is_error`), which is ignored;
  - deletions anchored to the right line;
  - the caps (ranges, touching refs plus a count);
  - a rerun from a step, where a carried step's ref has the original `run_id`.
- [ ] **Turn note**: the last note before the call, else the intent, else the mechanical line. It is cut at 200 characters, and markup and Markdown stay text.
- [ ] **Worker**:
  - `gate_waiting` carries `why` for a writer, for a loop's second pass and for an integration branch;
  - a saved branch version's `changes` carries it;
  - a replay that raises leaves `why` out and the gate still pauses.
- [ ] **API** (run from `packages/api`):
  - `GET /runs/{id}/gate` and `GET /runs/{id}/changes` return `why` to the contract;
  - `GET /runs/{id}/turns/{seq}` returns the turn with write contents cut;
  - it returns `404` for an unknown run and for a seq that is not an agent tool call;
  - an older gate with no `why` still returns `200`.
- [ ] **Web unit** (Vitest):
  - `hunkWhy` joins Monaco line changes to ranges and anchors, including a hunk spanning two refs and a deletion-only hunk;
  - `WhyList` rows and "Open turn";
  - `TurnPanel` has its three states, highlights the call, renders the note and answer as text (no HTML) and lists the touching turns;
  - a payload without `why` renders the diff as before.
- [ ] `pnpm lint` (no raw colours or arbitrary sizes), `pnpm typecheck`, `pnpm test`.
- [ ] `pnpm test:e2e`:
  - a hunk's turn opens from the dock's review sheet, the Inbox review and the changes sheet, by keyboard and by mouse, without leaving the page;
  - `a11y.spec.ts` (axe) passes with the panel open;
  - `layout.spec.ts` screenshots at 375 and 1440 px.
- [ ] Python: ruff, pyright and the engine, worker, store and API test suites, run per package as CI runs them.

## Manual / demo checks

- [ ] **Real run with GitHub Copilot.** A workflow whose writer changes several files and writes one file twice, then pauses at a gate. In the console's review sheet:
  - every hunk has a marker;
  - "Open turn" shows the turn that made the call, and its note matches the Activity tab;
  - the hunk written twice lists both turns.
  - Record the run id and what was checked in the PR.
- [ ] On that run, approve with an edit in a loop's earlier pass (or use a fixture run). The next pass shows "Edited at the gate" on those lines.
- [ ] A rerun from a step of that run: a carried-over hunk reads "Written in run <id8>" and opens the original run's turn.
- [ ] The Inbox review and "View changes" on the ended run show the same markers and panel.
- [ ] Look at the review sheet with the panel open at 375 and 1440 px, in light and dark:
  - no horizontal page scroll;
  - the panel replaces the diff below 1024 px;
  - `Esc` closes the panel, then the sheet.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] `tech-stack.md` (Gate review, Saved branches, Run console, decisions log) and `design-language.md` ("Why in a diff") are updated in the same PR.
- [ ] `CHANGELOG.md` has an entry under `## [Unreleased]`, and the roadmap row links this plan.
- [ ] No secret or full file content in the turn endpoint's response beyond the capped preview. Agent text is rendered only as text (rule 11).
- [ ] The real Copilot run is written up in the PR. Any bug it found has a `specs/lessons.md` entry.

# Plan: Edit share

Contract first: the counting rule as a pure function with fixtures, then storage, API and types, then the screens. The project works after each group.

## 1. Counting rule (engine)

- [ ] `packages/engine/src/agentic_engine/edit_share.py`: `EditCounts` and `FileEditCounts` (Pydantic, frozen):
  - `path`, `node_id`, `attribution` (`why` | `diff`), `agent`, `kept`, `edited`, `added`;
  - totals with `gates`, `gates_unedited`, `files`, `files_skipped`, `diff_fallback`;
  - `share` as a property; `None` when `agent + added == 0`.
- [ ] `count_file(before, after, why, approved) -> FileEditCounts`:
  - normalise `\r\n` to `\n`;
  - agent lines from `why.ranges` with `last.kind == "call"`, or from the `before`→`after` `SequenceMatcher` opcodes when `why` is missing or has `MAX_RANGES` ranges;
  - then the `after`→`approved` opcodes: in `equal` blocks, agent lines are `kept`; in `delete`/`replace` blocks, agent lines are `edited`; inserted lines beyond the agent lines a block removed are `added`.
  - Reuse the line splitting of `provenance_lines._lines`.
- [ ] `count_gate(changes, edits) -> EditCounts`: editable entries only, with non-editable ones in `files_skipped`; an unedited file is counted against its own `after`; `sum_counts` for the run's totals.
- [ ] `schemas/fixtures/edit-share-cases.json`, pinning:
  - no edits (0%);
  - one agent line rewritten;
  - agent lines deleted;
  - a pure person insert;
  - a longer rewrite;
  - an edit to a base line (`added`);
  - an edit to an earlier `gate_edit` range (`added`, not `edited`);
  - CRLF only (0%);
  - an added file;
  - an empty `after`;
  - `why` missing, and `why` at the cap (`diff`);
  - `agent + added == 0` (no share).
- [ ] `packages/engine/tests/test_edit_share.py` reads the fixture, plus property checks: `kept + edited == agent`, and the share stays between 0 and 1.

## 2. Storage

- [ ] Alembic `0057_edit_counts`: nullable JSONB `approvals.edit_counts` and `runs.edit_counts`. `Approval.edit_counts` and `Run.edit_counts` in `agentic_store.models`.
- [ ] `record_approval`: for an `approve` decision on a gate whose payload shows at least one editable change, and that is not a selection, breaker or adaptation gate:
  - compute `count_gate(_shown_changes(payload), edits)` (the edits after `check_edits` drops the no-ops);
  - store the result on the approval, and add it to `run.edit_counts` in the same transaction (the run row is already locked);
  - put the totals in the `gate.approved` audit details.
- [ ] `agentic_store.edit_share.history(session, workspace_id, workflow_id | template_id, tz, now)`:
  - ended runs with `edit_counts`, grouped by `workflow_version` and by ISO week of `finished_at` in the workspace time zone, over the last 12 weeks;
  - also gives the last-30-days and all-time totals.
- [ ] `packages/store/tests/test_edit_share.py` (Testcontainers Postgres), covering:
  - an approval with edits;
  - an approval without edits (0%);
  - a reject and a request for changes (nothing);
  - two approved passes of a loop gate (summed);
  - a selection gate (nothing);
  - a gate with only binary files (`files_skipped`, no share);
  - history by version and by week, with empty weeks and a time-zone edge.

## 3. API and types

- [ ] `agentic_api.runs.models`: `EditCountsOut` on the run summary (`edit_counts`, nullable) and on the approval answer.
- [ ] `GET /edit-share` route (exactly one of `workflow_id` and `template_id`, `422` otherwise; `404` for an unknown stored workflow in the workspace) returning `{window: {last_30_days, all_time}, by_week, by_version}`.
- [ ] `packages/api/tests/test_edit_share.py` (run from `packages/api`):
  - the summary carries the counts after an approval;
  - the endpoint returns both groupings;
  - the audit details hold counts and no content.
- [ ] Regenerate `web/openapi.json` and `web/src/api/schema.d.ts`.

## 4. Console: the Edited tile

- [ ] `web/src/runs/console/run-figures` (the stat strip):
  - an Edited `StatTile` when `edit_counts` has a share: `Percent`, then "N of M lines · K files" (`TokenCount`-style number formatting through the locale);
  - a tooltip naming the counting rule and any diff fallback;
  - a link to the history (`/workflows/<id>?history=1` or `/templates#<id>`).
- [ ] The strip lays out six tiles: two columns at 375 px, three at 768 px, six from 1280 px. Nothing changes for a run without the tile.
- [ ] Unit tests: tile absent before a counted approval, 0% shown for an unedited approval, fallback tooltip.

## 5. Workflow history

- [ ] `web/src/workflows/edit-share.ts`: `useEditShare({workflowId | templateId})`.
- [ ] `HistorySheet`:
  - a "Share edited" `StatStrip` (Last 30 days, All time, each with "N runs");
  - a "By week" list (week start as a date, `Percent`, runs; weeks with no runs in `placeholder`);
  - "Edited 12% · 5 runs" on each version row with counted runs;
  - loading, empty and error states;
  - `?history=1` opens the sheet.
- [ ] `template-gallery.tsx`: a quiet "Edited 14% over 30 days" line on a card with counted runs (one fetch per gallery load, not per card: the endpoint takes several `template_id`s, or the gallery reads a batched form; decide in the PR and record it in tech-stack).
- [ ] Unit tests for the sheet and the card, plus e2e `web/e2e/edit-share.spec.ts` with a mocked API: the tile appears after an approval with an edit, and its link opens the History sheet with the share. Add the new views to `a11y.spec.ts` and `layout.spec.ts`.

## 6. Specs, changelog and the real run

- [ ] `tech-stack.md`:
  - Gate review (counting at approval);
  - Run history (`edit_counts`);
  - a new "Edit share (14.3, API contract)" section;
  - Run console → Figures;
  - Builder canvas → Versions;
  - Start and settings (template card);
  - Audit log (`gate.approved` details);
  - decisions-log rows from requirements.md.
- [ ] `design-language.md`: the six-tile stat strip.
- [ ] `roadmap.md`: the 14.3 row links this plan.
- [ ] `CHANGELOG.md` under `[Unreleased]`.
- [ ] A real run on GitHub Copilot on the dev stack, with a gate approved with one edit, read in the console and the workflow's history (validation.md).

# Validation: Edit share

## Done when (from roadmap)

> A gate approved with edits shows the share people edited on the run and in its workflow's history

## Automated checks

- [ ] `packages/engine/tests/test_edit_share.py`: every case in `schemas/fixtures/edit-share-cases.json` passes. The cases are:
  - no edits;
  - a rewrite;
  - a delete;
  - an insert;
  - a longer rewrite;
  - an edit to a base line;
  - an edit to a `gate_edit` range;
  - CRLF only;
  - an added file;
  - an empty file;
  - `why` missing or at the cap;
  - no denominator.

  Property checks: `kept + edited == agent`, and the share stays between 0 and 1.
- [ ] `packages/store/tests/test_edit_share.py` (Testcontainers Postgres) covers:
  - an approval with edits is counted and summed on the run;
  - an approval without edits counts as 0%;
  - a reject, a request for changes, a selection gate and a checks-passed gate count nothing;
  - two approved loop passes are summed;
  - binary-only changes give `files_skipped` and no share;
  - history by version and by 12 weeks in the workspace time zone, with empty weeks listed.
- [ ] `packages/api/tests/test_edit_share.py` (run from `packages/api`) covers:
  - `GET /runs` and `GET /runs/{id}` carry `edit_counts` (`null` before);
  - the approval answer carries the gate's totals;
  - `GET /edit-share` returns `by_week` and `by_version`, answers `422` without exactly one id and `404` for an unknown workflow;
  - the `gate.approved` audit details hold counts and no file content.
- [ ] The migration upgrades and downgrades cleanly. Old rows stay `null`.
- [ ] Python: `uv run ruff check`, `uv run ruff format --check` and `uv run pyright` on the touched packages.
- [ ] Web: `pnpm lint && pnpm typecheck && pnpm test`. Unit tests check the Edited tile (absent, 0%, fallback tooltip), the History sheet (strip, weeks, version rows, the three states) and the template card line.
- [ ] `pnpm test:e2e`:
  - `edit-share.spec.ts`: the tile appears after an approval with an edit, and its link opens the History sheet with the share;
  - `a11y.spec.ts`: axe finds no serious issue on the console with the tile, the History sheet and the gallery;
  - `layout.spec.ts`: screenshots at 375, 768 and 1440 px, light and dark, with no horizontal page scroll.
- [ ] The OpenAPI types are regenerated, and `web/openapi.json` matches the API.

## Manual / demo checks

- [ ] A real run on GitHub Copilot on the dev stack (never Claude: memory "real runs use Copilot"). Use a stored workflow, or "Plan, build and review", whose gate shows a writer's diff:
  1. Approve the gate after editing one agent-written line and adding one line of your own.
  2. Expected: the console's Edited tile shows the share, with "N of M lines · 1 file" under it. Check N and M by hand against the diff: 1 edited, 1 added, M agent lines from the `why` list.
  3. Start a second run of the same workflow and approve it untouched. Expected: the run shows 0%, and the History sheet's week row shows both runs with the combined share.
  4. Read the gate step by step in the console: `why` is present, so the tile's tooltip names no diff fallback.
- [ ] Look at the console, the History sheet and the template gallery at 375 and 1440 px, in light and dark. Check the tile layout with six tiles, the quiet zeros and the empty state for a workflow with no counted runs.
- [ ] A run with no counted approval (a docs run approved without changes, or a report-only audit) shows no Edited tile and no empty cell.

## Merge criteria

- [ ] All checks above pass in CI (compare any red job with `main`'s CI before blaming the branch).
- [ ] `tech-stack.md`, `design-language.md`, `roadmap.md` (the 14.3 plan link) and `CHANGELOG.md` are updated in the same PR.
- [ ] No file content in audit details, events or logs: counts only.
- [ ] The real Copilot run is described in the PR body: the run id, the expected and shown share, and screenshots of the tile and the History sheet.

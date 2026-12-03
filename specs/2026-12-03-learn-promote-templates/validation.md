# Validation: Learn from runs and promote flows to templates

## Done when (from roadmap)

> Highly rated flows are offered as templates

Made checkable: a stored workflow version with at least 3 ended runs, at least 80% of them completed and at least 2 up ratings (more ups than downs) appears under "From your workspace" on the start screen, and the Architect's `search_templates` returns it. A run started from that card runs that version. A down rating that breaks the rule takes it out of both.

## Automated checks

- [ ] **Promotion rule (engine, unit):** every case in `schemas/fixtures/promotion-cases.json` gives its expected answer.
- [ ] **Run record (store, Postgres):** one `run_learning` row per end status (completed, failed, cancelled, expired); a rerun gets its own row; draft ops proposed and accepted, person ops by kind, gate edits and send-backs, and adaptations are counted; a replayed end event writes one row.
- [ ] **Ratings (store and API):** set, change and clear a rating; `409 run_not_ended` for a live run; `422` for a long note; another workspace's run is `404`; the audit holds the value and never the note.
- [ ] **Workspace templates (store, Postgres):** promoted when the rule passes; withdrawn on a down rating, with an older passing version taking its place; a hidden version is not offered again and a newer passing version is; nothing crosses workspaces; `template.*` audit entries are written.
- [ ] **`GET /templates?workspace_id=`:** built-in templates first, then workspace templates with `source`, `workflow`, `requires` and `evidence`; without `workspace_id` the answer is unchanged.
- [ ] **`requires_of` matches `workflowRequires`:** a shared fixture is read by both an engine test and a Vitest.
- [ ] **Architect:** `search_templates` ranks a matching workspace template first for its goal; `id` returns its outline; `from_template` with a workspace id makes a valid draft whose `based_on` names the version; accept makes version 1 from it; an Autonomous launch from it is not refused as `not_from_template`; the registry test pins the new legs; a test asserts the answer and tools the Architect receives (lessons 1).
- [ ] **Web (Vitest):** the rating control (pressed state, note dialog, error); the gallery section (evidence line, Hide confirm, hidden when empty); opening a card starts the workflow run sheet at the version.
- [ ] **Playwright e2e:** seed through the API a stored workflow with three completed runs, then rate two of them up in the console. The card appears under "From your workspace". Start a run from it, and the new run's header shows that workflow and version. Hide removes the card. `a11y.spec.ts` (axe) and `layout.spec.ts` cover the start screen and the console at 375, 768 and 1440 px, light and dark.
- [ ] `uv run pytest` for engine, store, api, tools and worker (from each package's directory); `uv run pyright`; `uv run ruff check`.
- [ ] `cd web && pnpm lint && pnpm typecheck && pnpm test && pnpm test:e2e`.

## Manual / demo checks

- [ ] **Real Copilot Architect run (lessons 1):** on the dev stack, with a stored workflow promoted as above, start a draft through the goal sheet (Copilot) with a goal that matches it. Read the draft's Activity step by step. `search_templates` returns the workspace template, the Architect calls `from_template` with `workspace:<id>`, the draft is valid, and "Based on <workflow name>" is shown. Accept it, and version 1 is that version's spec.
- [ ] **Withdrawal on the dev stack:** rate one more run down until the rule fails. The card leaves the gallery, and the audit log reads "… is no longer offered as a template".
- [ ] **Look at the screens:** the start screen with a workspace section, and the console with a rating, at 375 and 1440 px, light and dark. The evidence line wraps without cutting (lessons 19).

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] The real Copilot run has been read step by step, and what it showed is written in the PR.
- [ ] `tech-stack.md` (API contract section, UI sections, decisions log), `roadmap.md` (the plan linked on 9.9, the note on 15.2) and `CHANGELOG.md` are updated in the same PR.
- [ ] No note text in any audit entry or log line, and a rating note and a workflow's name are shown as text only (rule 11).
- [ ] A `lessons.md` entry, if the real run went wrong in a way tests did not catch.

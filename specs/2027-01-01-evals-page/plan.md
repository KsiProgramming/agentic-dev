# Plan: Evals page

Work stays on the local `agentic-dev` stack. Each group leaves the project working and can be one commit.

## 1. Figures in the engine

- [x] `agentic_engine/golden/figures.py` (pure): `CaseRuns` in (case, hashes, sealed, one entry per run with status, scores and cost), `VersionFigures` out (passing, total, not judged, score, judge, trajectory, cost per passing case, whether the cost is partial).
- [x] Reuse `gate.typical` for a case's result. Do not write a second rule.
- [x] `comparable(before, after)`: cases changed, rubric changed, or the same.
- [x] `schemas/fixtures/eval-figures.json` and its test: one case run three times, a case with no price, no price at all, nothing passed, a run not judged, a sealed case, no case.

## 2. History of the built-in templates

- [x] `GoldenHistory` model and `schemas/golden-history.v1.json`, through `scripts/export_workflow_schema.py`.
- [x] `write_baseline` also adds one entry to `<out>/evals/<template>/history.json`. The entry covers every case of the baseline, each with its own `recorded_at`, so a partial recording still makes a whole row. `scripts/golden_eval.py` copies it out with the baseline.
- [x] `replay --check`: the last entry agrees with `baseline.json`. With `--against <ref>`, the entries at that ref are unchanged and come first.
- [x] Fill in the three entries from the baselines at `dd2b576c`, `1d47c457` and `3a3c93a6`. Compute the missing workflow hashes with today's `workflow_hash` on the templates as they were. Where that fails, leave the hash empty and do not claim "Same workflow".
- [x] `packages/api/Dockerfile`: ship only the `history.json` files. Add an API setting for the folder, with the repo's `evals/` as the default in development. If the folder is missing, log a warning and list no built-in template.

## 3. Reading the stored evaluations

- [x] `agentic_store/evaluation_history.py`: for a workflow and provider, each version's cases and runs, from completed evaluations, both sides, with reused results found by case, rubric and provider and no age limit.
- [x] One query for the whole list, not one per workflow. Read the few fields needed from `result`, not the whole JSON.
- [x] Gate records per version, from `workflow_publications` and `workspace_templates`.
- [x] Store tests on Postgres: a version only measured as the previous side, a reused result, a cancelled evaluation left out, two providers, a case replaced under the same name, another workspace's rows never returned.

## 4. API

- [x] `agentic_api/evals/` with the three routes. Both kinds answer the same shape (`kind`, `id`, `name`, `providers`, `versions`), so the web draws one page.
- [x] Cases go through `evaluation_shown`.
- [x] `404` for an unknown workflow or template. A deleted workflow is not listed.
- [x] API tests, with a sealed case among the rows. Regenerate OpenAPI and `web/src/api/schema`.

## 5. Specs for the screens first

- [x] tech-stack → UI design system: an "Evals (17.4)" section, and Evals in the app shell's sidebar list.
- [x] design-language: the trend chart. One `foreground` line with dots on `border` gridlines, a gap where versions are not comparable, `text-caption` labels, no status colour, no animation.

## 6. Screens

- [x] Read `web/AGENTS.md` and the Next.js docs it names before writing a route.
- [x] `web/src/evals/`: API hooks, `evals-view.tsx` (list), `eval-view.tsx` (one subject), `versions-table.tsx`, and `web/src/app/evals/` with its two detail routes.
- [x] `web/src/components/trend-chart.tsx`: SVG sized to its box, one value per version, `null` leaves a gap, one point draws a dot. The chart has a text summary for screen readers; values are read in the table.
- [x] Values use `Percent`, `Money` (its usage form, for "≥" and "—"), `RelativeTime`, `IdChip`, `StatStrip` and `StatusBadge`. Changes against the version before are neutral text.
- [x] Table from `md`, cards below. Loading, empty and error states. The empty state says what a golden case is and links to Workflows.
- [x] Sidebar item, breadcrumbs (readable ids), and the link from the "Golden cases" sheet.
- [x] Component tests: each empty figure, comparable or not, one version, 30 versions, a provider change, a sealed case.

## 7. Browser tests

- [ ] `web/e2e/evals.spec.ts` on the real API and fake stack: reuse `e2e/gate.ts`, evaluate two versions, and read both on the page.
- [ ] Add list, detail, empty and error pages to `a11y.spec.ts` and `layout.spec.ts`.

## 8. Real run and figures by hand

- [ ] Start Docker and rebuild the stack's API, worker and web from the branch.
- [ ] Do the real run and the hand check of `validation.md`. Write the numbers in `findings.md`.

## 9. Docs

- [ ] tech-stack: an "Evals (17.4, API contract)" section, the history file under "Golden cases", decisions-log rows, and the two "Out of scope" lines that name 17.4.
- [ ] roadmap: link this plan in the 17.4 row.
- [ ] `docs/operations/golden-cases.md`: the history file, and how to read the page.
- [ ] `CHANGELOG.md` under `[Unreleased]`, and a lesson if the real run shows something the tests missed.

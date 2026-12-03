# Plan: Learn from runs and promote flows to templates

One PR, built store first, then API, then web, then the Architect. The project works after each group. Read `specs/lessons.md` (rules 1, 16, 17 and 18) before group 6.

## 1. Run record

- [ ] Alembic `0052_run_learning`: `run_learning` (`run_id` PK and FK, `workspace_id`, `workflow_id`, `workflow_version`, `spec_revision`, `adaptations` JSONB, `draft_id`, `draft_ops_proposed`, `draft_ops_accepted`, `person_ops` JSONB (counts by kind), `gates` JSONB (`approved`, `approved_with_edits`, `rejected`, `sent_back`), `status`, `pr_opened`, `active_ms`, `cost_usd`, `finished_at`). Index `(workspace_id, workflow_id, workflow_version)`.
- [ ] `agentic_store.learning`: `build_record(session, run)` reads the run row, its draft and its decisions, the workflow versions between the draft's accepted version and the one run, and the gate decisions. `write_record` inserts with `on conflict do nothing`, so a replayed end event writes nothing twice.
- [ ] Sink (`agentic_store.sink`): call `write_record` in the same transaction as `run_completed`, `run_failed` and `run_cancelled`. `status` is `expired` when `run_cancelled.expired`.
- [ ] Tests (Postgres): one record per end status; a rerun has its own; a draft's proposed and accepted ops are counted; person ops are counted by kind; gate edits and send-backs are counted; a replayed event writes one row.

## 2. Rating and the promotion rule

- [ ] Alembic `0053_run_ratings`: `run_ratings` (`run_id` PK and FK, `workspace_id`, `value` (check `up`/`down`), `note` (≤ 500), `rated_at`, `updated_at`).
- [ ] `agentic_store.ratings`: `set_rating`, `clear_rating`, `rating_of`; workspace in every read and write.
- [ ] `agentic_engine.learning.promotion`: `Evidence {runs, completed, cancelled_by_person, ups, downs}` and `is_highly_rated(evidence) -> bool | reason`, with `MIN_RUNS`, `MIN_COMPLETED`, `MIN_UPS` and their docstrings saying 9.10 calibrates them.
- [ ] `schemas/fixtures/promotion-cases.json`: the edge cases (2 runs, 3 runs at 66%, a person's cancel left out, an expiry counted, ups equal to downs, 1 up) with the expected answer. An engine test reads it. The web shows the evidence the API returns and does not repeat the rule.
- [ ] Tests: the fixture cases; a rating is scoped to its workspace; an unended run cannot be rated.

## 3. Workspace templates

- [ ] Alembic `0054_workspace_templates`: `workspace_templates` (`workspace_id`, `workflow_id`, `version`, `promoted_at`, `withdrawn_at`, `evidence` JSONB), unique on `(workspace_id, workflow_id)` for the live row, plus `workspace_template_hidden` (`workspace_id`, `workflow_id`, `version`, `hidden_at`).
- [ ] `agentic_store.workspace_templates.refresh(session, workspace_id, workflow_id)`: work out the evidence per version, choose the newest version that passes and is not hidden, then promote, move or withdraw it, writing `template.promoted` or `template.withdrawn`. Called after `write_record` (sink) and after `set_rating` and `clear_rating` (API), in the same transaction.
- [ ] `requires_of(spec)` in the engine: the connections a spec needs (claude, github, jira), the server-side mirror of `workflowRequires`, with a shared fixture so the two cannot drift.
- [ ] Tests (Postgres): a version crosses the rule and is promoted; a down rating withdraws it and an older passing version takes its place; a hidden version is never offered again and a newer passing version is; another workspace sees nothing.

## 4. API

- [ ] `PUT /runs/{id}/rating`, `DELETE /runs/{id}/rating` (`404` for an unknown run, `409 run_not_ended`, `422` for a note that is too long). Audit `run.rated`, `run.rating_cleared` with the value only.
- [ ] `GET /runs/{id}` gains `rating {value, note, rated_at}`.
- [ ] `GET /templates` takes `workspace_id`; `TemplateOut` gains `source`, `workflow {id, version}` and `evidence`. Built-in templates first, then the workspace's, by name.
- [ ] `POST /workspace-templates/{workflow_id}/hide {version}`: `204`; `404` when the version is not the one offered. Audit `template.hidden`.
- [ ] Audit formatter: the five new actions, in plain sentences.
- [ ] Regenerate the OpenAPI client. Tests for every answer above.

## 5. Web

- [ ] `RunRating` (`web/src/runs/console/run-rating.tsx`) in the console header for an ended run: two icon buttons (`ThumbsUp`, `ThumbsDown`, `aria-pressed`, `aria-label`), a dialog for the note, a toast once saved, and the rating as given. Loading and error states, and keyboard reachable.
- [ ] Gallery (`web/src/templates/template-gallery.tsx`): a "From your workspace" section after the built-in cards, from the same `listTemplates` call. Each card has the name, description, `Requires` chips, `workflow id · version N` in mono and the evidence line in `foreground-secondary`. Opening a card opens the workflow run sheet at that version. A "⋯" menu holds Hide, with a confirm dialog. No section when there are none. `LoadingState`, `EmptyState` and `ErrorState` come from the page's existing states.
- [ ] Audit log: the new actions read as sentences.
- [ ] Vitest for the rating control, the section and Hide. `pnpm lint`, `pnpm typecheck`, `pnpm test`.

## 6. Architect retrieval

- [ ] `search_templates` (`agentic_tools.architect.server`): also rank the workspace's templates (`workspace:<workflow_id>`, name, description, intents and keywords left empty, so the lexical rank uses name and description) with their evidence as the success bonus. `id` returns the version's outline. The tool's manifest legs become `private`; update the registry test.
- [ ] `from_template {id: "workspace:..."}`: the version's spec is the round's base; `based_on` gains `workflow {id, version}`. `accept_draft` and `launch_draft` (`template_start`) make version 1 from it; a template withdrawn since then still accepts, because the version exists. A deleted workflow ends with `409 draft_no_longer_valid`.
- [ ] Tell the Architect what these are: one sentence in `ARCHITECT_INSTRUCTIONS` and in the tool's description (lessons 16, 17).
- [ ] Engine test that asserts what the Architect receives: the `search_templates` answer for a goal that matches a workspace template, and the request's tools (lessons 1).
- [ ] Real Copilot draft (see validation.md); add a `lessons.md` entry if it goes wrong in a way tests missed.

## 7. Specs and changelog

- [ ] `tech-stack.md`: a "Learning and workspace templates (API contract)" section; "Start and settings" gains the gallery section; "Run console" gains the rating; the Architect tools line says that `search_templates` reads workspace templates; decisions-log rows for the choices in requirements.md.
- [ ] `roadmap.md`: 9.9's row links its plan. 15.2's row notes that the table exists.
- [ ] `CHANGELOG.md`: an entry under `## [Unreleased]`.

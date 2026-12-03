# Learn from runs and promote flows to templates

Roadmap phase: 9.9
Branch: plan/9.9-learn-promote-templates

## Context

Milestone 9 is next up, and 9.1–9.8 are done: the Architect drafts a workflow from a goal, starts from the closest template (9.6), runs on its own within a budget (9.7) and adapts a run at checkpoints (9.8). It does not learn yet. A flow that a team built, edited and ran well stays a stored workflow under Workflows, and the gallery and `search_templates` offer only the code templates in `agentic_engine.templates`.

9.9 closes that loop. It keeps one record per ended run (the final graph, what people changed, the outcome), lets a person rate a run, and offers a stored workflow version that passes a rule as a template, in the gallery and to the Architect.

- **Mission:** "Flow Architect quality" in How we measure success (success rate, edit distance, cost compared with the best known template); principle 1 (one spec: a workspace template is a stored version, not a copy); principle 6 (transparency: why a flow is offered is shown); principle 5 (a note on a rating and a workflow's name are data); principle 3 is untouched (a template from a workspace keeps its gates, and the one validator still refuses an ungated write).
- **Roadmap:** "whichever of 9.9 and 15.2 is planned first builds" the storage for workspace templates. 9.9 is first, so it builds `workspace_templates`. 15.2 adds "Publish as template" by a person, with a name, an icon and parameters bound by path, on the same table.
- **Tech stack:** Postgres with Alembic (next is `0052`), the sink that keeps `runs` rows (`agentic_store.sink`), `GET /templates` (`agentic_api.templates.routes`), `POST /runs` with `stored_workflow` (5.7), the workflow run sheet (`web/src/runs/new-run`, `workflowRequires` in `readiness.ts`), `rank_templates` (`agentic_engine.templates.search`) and `from_template` (9.6).
- **Depends on:** 5.7 (runs of a stored version), 9.6 (`search_templates`, `based_on`), 9.7 (Autonomous launches only from a template), 9.8 (spec revisions). None is open.
- **Unblocks:** 9.10 (it reads these records for success rate and edit distance, and calibrates the rule's thresholds), 15.2 (publishes into the same table), 14.3 (its edit share adds a column to the record).

## Scope

### In scope

- **Run record (`run_learning`).** One row per ended run, written by the sink in the same transaction as `run_completed`, `run_failed` or `run_cancelled` (an expired gate is a cancel with `expired`):
  - *Final graph:* `workflow_id` and `workflow_version` (null for a template or an ad hoc spec), `spec_revision` at the end and `adaptations` (9.8: applied and by whom). The spec is not copied: versions and revisions are append only.
  - *Edits:* for a workflow an Architect draft became, the draft's id, the ops it proposed and how many were accepted (9.5 decisions), and the ops people made on later versions up to the one run (`workflow_versions.ops` counted by kind). Gates approved, approved with edits (3.6), rejected and sent back (7.8, 13.12).
  - *Outcome:* the end status (`completed`, `failed`, `cancelled`, `expired`), whether a PR was opened (`pr_url`), `active_ms`, `cost_usd`, `finished_at`.
  - A rerun gets a record of its own. A run that ended before 9.9 has none (no backfill).
- **Rating.** A person rates an ended run up or down, with an optional note (at most 500 characters, plain text). One rating per run; it can be changed or removed. Any ended run can be rated; only runs of a stored version count toward promotion. Audit `run.rated` (the value, never the note).
- **Promotion rule.** A pure function over a version's records and ratings (`agentic_engine.learning.promotion`). A version is **highly rated** when it has at least `MIN_RUNS = 3` ended runs, a share completed of at least `MIN_COMPLETED = 0.8`, at least `MIN_UPS = 2` up ratings and more up than down. Runs a person cancelled are left out of the share; expired and failed runs count against it. The thresholds are constants until 9.10 calibrates them. A shared fixture pins the cases.
- **Workspace templates (`workspace_templates`).** One row per stored workflow, pointing at its newest highly rated version, kept up to date when a record or rating is written. It refers to the version and keeps no spec copy. A version that stops passing (a new down rating, a failure) is withdrawn and an older passing version takes its place, if there is one. Hide is per version: a hidden version is never offered again, and a newer version that passes is. Audit `template.promoted`, `template.withdrawn`, `template.hidden`.
- **API.**
  - `PUT /runs/{id}/rating {value: up | down, note?}`, `DELETE /runs/{id}/rating`. `GET /runs/{id}` carries `rating`.
  - `GET /templates?workspace_id=` adds the workspace's templates after the built-in ones: `source: builtin | workspace`, `workflow {id, version}`, `requires` (worked out from the spec), `input` (the spec's) and `evidence {runs, completed, ups, downs}`. No `parameters` beyond the run input (15.2 binds them).
  - `POST /workspace-templates/{workflow_id}/hide {version}`.
  - A run from a workspace template is `POST /runs` with `stored_workflow {id, version}`: no new run path.
- **Web.**
  - Console: a "Was this run useful?" control on an ended run (two icon buttons with `aria-pressed` and labels, the note in a dialog), the rating shown once given.
  - Start screen: a "From your workspace" section after the built-in cards. Each card shows the name, description, `Requires` chips, the workflow id and version in mono, and why it is offered ("4 of 5 runs completed · 3 rated useful"). Clicking it opens the workflow run sheet at that version. A "⋯" menu holds Hide, confirmed in a dialog. The section is not shown when it is empty.
- **Architect.** `search_templates` ranks workspace templates beside the built-in ones (id `workspace:<workflow_id>`, the outline read from the version's spec, no parameters). Its legs become `private`. `from_template` takes such an id; `based_on` records the workflow and version. Accepting or launching makes version 1 from that version's spec. An Autonomous launch from a workspace template passes `not_from_template`, and the other guardrails still apply.

### Out of scope

- Publishing by a person, a template's icon, and parameters bound by path: 15.2.
- Metrics, evaluation sets and calibrating the thresholds: 9.10.
- Edit share by line at a gate: 14.3 (the record counts gate edits, not lines).
- Whether a PR was merged: no webhook tracks it yet (18.5, 18.6).
- Ratings by named users: no users exist yet, so a rating is the workspace's.
- Sharing templates across workspaces, and moving the built-in templates into the table.
- A ratings page or rating history: one rating per run, shown on the run.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| What "highly rated" means | Person ratings and the recorded outcome, together | "Rated" asks for people's judgement; outcome alone would offer a flow that completes but does nothing useful. The outcome guards against a flow two people liked once. |
| How a flow is offered | Offered on its own when the rule passes; a person can hide it | The roadmap row and `ideas.md` say 9.9 promotes on its own; a person publishing is 15.2. Hide keeps a person in control of the gallery. |
| Unit of promotion | A stored workflow **version**; one template per workflow, at its newest passing version | Versions are immutable (5.1), so what was rated is what is offered. A newer version starts with no record and does not inherit ratings. |
| Template storage | A row that refers to `(workflow_id, version)`, no spec copy | One spec (principle 1). 15.2 adds its own fields to the same row. |
| Run record | Written by the sink when the run ends, not worked out when read | The sink already holds the end status and the run row; the record is cheap to read for the gallery, `search_templates` and 9.10. |
| Thresholds | `MIN_RUNS = 3`, `MIN_COMPLETED = 0.8`, `MIN_UPS = 2`, ups > downs, as constants | Placeholders, like 9.6's estimate constants and 9.8's `PLAN_FACTOR`, until 9.10 measures them. |
| Rating scope | Any ended run, one rating per run, changeable | No users yet (roadmap intro). Ratings on template runs are kept for 9.10 even though they promote nothing. |
| Parameters of a workspace template | None beyond the spec's `input` | Binding parameters by path is 15.2's. |
| Architect retrieval | Workspace templates in `search_templates` and `from_template`; legs become `private` | Learning should reach the Architect, not only the gallery. The Architect has no egress or write tool, so the trifecta stays closed (13.9). |

## Open questions

- None that blocks the plan. The thresholds are placeholders by design (9.10).

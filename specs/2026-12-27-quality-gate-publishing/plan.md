# Plan: Quality gate on publishing

Read `specs/lessons.md` first (rules 1, 10, 21, 26, 28 and 29), and `docs/operations/golden-cases.md`. Work on the user's own `agentic-dev` stack: no second stack, cloned database or one-off containers. Real runs use Copilot. Groups 1 to 5 meet "Done when"; each group is one or more commits that leave the tests green.

## 1. Cases and the gate rule (pure)

In `packages/engine/src/agentic_engine/golden/`:

- [x] `cases.py`: split `GoldenCase` into a shared base and two kinds. The file format of `evals/` does not change. `WorkflowCase` has no `template` or `parameters`, and adds `sealed` and `judge_reads` (globs).
- [x] `check_case(case, spec, rubric)`: `ends` is a gate of the version or `completed`, `tests_pass` needs evidence, `min_judge` needs a rubric, and `jira_issue` and `spec_file` inputs are refused. Run it when a case is saved and again when an evaluation starts, since a later version may drop the gate.
- [x] A content hash per case. `rubric.py`: the rubric's `template` becomes optional, with the hashes of the existing rubrics unchanged.
- [x] `gate.py`: `is_worse(before, after)`, `confirmed(before, attempts)` and `decide(cases, before, after) -> GateDecision` (`allowed`, `not_evaluated`, `incomplete`, `worse`, with the cases and their before and after).
- [x] `schemas/fixtures/publish-gate.json` covers every row of the requirements' table, 1 of 3 and 2 of 3 worse runs, a case that failed before and still does, and a changed case. Export the schemas.

## 2. Storage

- [x] Alembic `0066_workflow_evaluations`:
  - `workflow_cases` and `workflow_rubrics` (one per workflow);
  - `workflow_evaluations` (version, previous version, frozen cases and rubric, provider, status, lease, current case run);
  - `evaluation_results` (version, case hash, rubric hash, provider, attempt, result, run), append only;
  - a nullable `gate` JSON on `workflow_publications` and `workspace_templates`: the decision, and the override's reason.
- [x] `agentic_store/evaluations.py`: cases, evaluations (claim, renew, release, finish, cancel, as `definition_drafts` does) and `gate_for(session, workspace, workflow, version, target)`.
- [x] Case and rubric changes lock the `Workflow` row, as a publish does.
- [x] Runs with trigger `evaluation`:
  - created with `run_record` off;
  - no `run_learning` row;
  - left out of `list_run_summaries`, `list_changed_run_summaries`, `count_runs`, `run_search`, `baselines`, `edit_share` and `architect_metrics`. Go through every reader of `Run`, and add one test that seeds an evaluation run and checks each of them.
- [x] Audit: `workflow.case_added`, `case_replaced`, `case_deleted`, `rubric_changed`, `evaluation_started`, `evaluation_ended`. Ids, hashes and results only.

## 3. Evaluation on the worker

- [x] Move what the CLI and the job share out of `golden_eval`: collecting the outcome, the judge's material and the judge itself. The CLI keeps working as it does. The job imports them from `golden_eval`; the proposal of group 6 reads the database through `agentic_store` and needs none of the collector.
- [x] Read the repo with the installation's token when there is one. Pass it through the environment, never in the URL or the arguments, and use the worker's `clone_source` so the fake GitHub App works.
- [x] `evaluation_jobs.py`, a new job kind. Each step does one thing, then releases the lease: start the next case run, or read a stopped one, judge it, cancel it and store the result. A sweep queues an evaluation again when its run has stopped or passed its `timeout_s`.
- [x] Order: missing results of the previous version, then the new version, then two more runs of each worse case.
- [x] The job has no code that approves. The sandbox is removed as soon as the outcome is read, not after the workspace's time to live.
- [x] Cancelling an evaluation cancels its current run. A restarted worker continues from the stored results and does not run a finished case again.
- [x] `judge_reads` limits what the judge is given, and its input says that it is a selection. The size cap still applies.

## 4. API and gate

- [x] Under `/workflows/{id}`: `GET`, `POST /cases`, `PUT`, `DELETE /cases/{case_id}`; `GET`, `PUT`, `DELETE /rubric`; `POST /evaluations {version, target, provider?, connection?}`; `GET /evaluations/{evaluation_id}` and its `/cancel`; `GET /gate?version=&target=`.
- [x] `target` is `composite` or `template`: each has its own previous version.
- [x] Both publish routes call `gate_for` inside their transaction and answer `409` with `not_evaluated`, `evaluation_incomplete` or `scored_worse` and the cases. Both take `override {reason}`.
- [x] Sealed cases are cut down in one function that every response goes through.
- [x] `workspace_templates.refresh`: skip a version newer than the live one when the gate does not allow it. Call `refresh` when an evaluation ends. Return why a version is held in `GET /workflows/{id}/template`.
- [x] Regenerate `web/src/api/schema.d.ts`.

## 5. Builder screens

Read `web/AGENTS.md` and `specs/design-language.md` first.

- [x] `golden-cases-sheet.tsx`: cases with their last result, add from a file, replace, delete (with a confirmation), the sealed choice with what it means, and the rubric. All three data states.
- [x] `gate-result.tsx`, used by `PublishDialog` and `PublishTemplateSheet`: the state, "Run cases" with the number of runs and the cost limit, live progress, the worse cases with before and after and a link to each run, the case changes since the last publish, and "Publish anyway" with a required reason.
- [x] The history shows "Not evaluated", "Passed its cases" or "Published with an override" with its reason, as plain text or `StatusBadge`. The Template section says why a promotion is held.
- [x] The run page of an evaluation run says "Evaluation · <case>" and links back to the workflow.
- [x] **Real refusal:** do the manual check of `validation.md` here, before going on.

## 6. Case from a run

- [x] `POST /workflows/{id}/cases/from-run {run_id}` returns a proposal and stores nothing. Refused for a run with no GitHub repo or base commit, or one still going.
- [x] "Save as golden case" on the run page: name, stopping point, allowed changes, found files and findings as unticked boxes, limits, sealed. It saves through `POST /cases`.
- [x] The usual figures say that they come from one run.

## 7. Built-in template guard

- [x] `Recording.workflow_hash`: the hash of the workflow built with the case's parameters, without default values, names, descriptions and rationales. `replay --check` fails when it differs, naming the case and the command to run.
- [x] `replay --check --against <ref>`: compare with the baseline at `ref` using `is_worse`. `ci.yml` fetches `main` and passes it.
- [x] `--update-baseline --accept "<reason>"` writes the reason beside each worse case in `baseline.json`. Without it, a worse case is not written.
- [x] Record the full set live on Copilot so that every recording has its hash.

## 8. Measures and end-to-end test

- [x] `web/e2e/publish-gate.spec.ts` on the fake stack: save a case from a run, publish, remove the step that writes the file, see the refusal with the case's name, restore the step, evaluate, publish. Add the new screens to `a11y.spec.ts` and `layout.spec.ts`.
- [x] False refusals: evaluate an unchanged version 10 times on Copilot, on three cases, one with a judge floor. Apply the rule in "Open questions" if more than one is refused.
- [x] `findings.md`: the refusal, the false refusals, times, costs and follow-ups.

## 9. Docs and specs

- [x] tech-stack: a "Publishing gate (17.3, API contract)" section, the two publish contracts, the promotion rule, "Golden cases", the UI section and decisions-log rows.
- [x] roadmap: link this plan in the 17.3 row, and reword it to "cannot be published, unless a person overrides it with a reason". The "Next up" line still names Milestones 9 and 14, which are done. That line asks for its own PR, so correct it there and close #263, which is out of date too (not part of this branch; left open).
- [x] `docs/operations/golden-cases.md`: cases of a team's workflow, sealed cases, reading a refusal, overriding, and "What the PR check does not do", which is no longer true for templates.
- [x] `docs/security/security-model.md`: what a sealed case protects from, and what it does not (a person with database access).
- [x] `CHANGELOG.md` under `[Unreleased]`, and a lesson if a real run goes wrong in a way the tests missed.

## 10. After the real runs

- [x] "Generate docs" asks for full paths; measured on `docs-gildedrose`, both docs cases recorded again.
- [x] Judge floors: the line in the cases sheet and the gate, the floor proposed from a run, the unmet floor on a refused case (never for a sealed one), runbook and tests.

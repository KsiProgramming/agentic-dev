# Validation: Quality gate on publishing

## Done when (from roadmap)

> A prompt change that lowers a template's score is refused at publish, naming the cases that got worse

In checkable terms, on a workflow published as a template with golden cases:

- a version with a weakened prompt is refused by `POST /workflows/{id}/template` with `scored_worse`, and the dialog names each worse case with its result before and after;
- the same change to a built-in template fails CI, naming the cases.

## Automated checks

- [x] **Gate rule:** the fixture covers every row of the requirements' table, 1 of 3 and 2 of 3 worse runs, a case that failed before too, and a changed case.
  Evidence: `test_golden_gate.py` over `schemas/fixtures/publish-gate.json`.
- [x] **Both publish routes** refuse and allow by that rule. A case changed at the same moment as a publish cannot slip past the check (Postgres test with two transactions).
  Evidence: `test_both_publications_refuse_and_allow_by_the_gate`, `test_a_case_cannot_change_between_the_check_and_the_publication`.
- [x] **Previous version:** the right one for a composite and for a template, also after an unpublish. Results older than 7 days, or from another provider, case or rubric, are not reused.
  Evidence: store `test_the_previous_versions_results_are_reused_only_while_they_hold`, `test_the_template_measures_against_the_last_one_offered_even_unpublished`.
- [x] **Override:** refused with no reason and before any evaluation. Otherwise it is stored on the version and in the audit log.
  Evidence: `test_an_override_needs_a_reason_and_is_kept`, and the override on the real stack.
- [x] **Promotion:** a newer, highly rated version that is worse or not evaluated does not replace the current one. It does once its evaluation passes. A workflow with no cases behaves as before.
  Evidence: `test_a_newer_version_is_promoted_only_when_the_gate_allows_it`.
- [x] **The job:** one worker finishes an evaluation without blocking, and another run started meanwhile also finishes. After a restart in the middle, no finished case runs again. Cancel stops the current run.
  Evidence: `test_evaluation_jobs.py`: restart, cancel, a run started meanwhile. The time-limit test failed once under load and passed alone 3 of 3.
- [x] **Nothing is approved:** no `approvals` row, push or pull request from an evaluation, also with run records on in the workspace.
  Evidence: `test_a_worse_version_is_refused_and_nothing_is_approved_or_listed`, `test_an_evaluations_run_has_no_record_learning_approval_or_rating`.
- [x] **Evaluation runs stay out** of the runs list and its counts, the Inbox, promotion evidence, cost baselines, edit share, the Architect's metrics and its run search.
  Evidence: `test_an_evaluations_run_is_left_out_of_everything_people_count`.
- [x] **Sealed cases do not leak.** A case holds a unique marker in each hidden field. The marker is in none of these:
  - any agent's request, the judge's included, and any tool answer;
  - the sandbox's files and environment;
  - the Architect's context and tools;
  - every API response about the workflow, its cases, evaluations and runs;
  - the audit log and the worker's logs.
  Evidence: worker and API marker tests cover agent and judge requests, audit, logs and API responses. The sandbox and the Architect are not asserted: no code gives either a case.
- [x] **What agents receive:** the request of an agent in an evaluation run equals that of an ordinary run on the same input. Nothing says that it is a test.
  Evidence: `test_a_run_started_meanwhile_finishes_too_and_agents_are_told_nothing_of_a_test`.
- [x] **Private repos:** the token is not in the arguments, the logs or an error message.
  Evidence: `test_a_private_repos_token_goes_to_git_by_its_environment_only`.
- [x] **Case from a run:** no expectation is ticked in the proposal, and nothing is stored before the person saves.
  Evidence: `test_a_case_is_proposed_from_a_stopped_run_with_nothing_expected_or_stored`, `save-case.test.tsx`.
- [x] **Built-in guard:** a changed instruction with the old recording fails; a new default field in the schema does not; a recording worse than `main`'s baseline fails, and passes with an accepted reason.
  Evidence: engine and golden tests, and the scratch change on the real tree.
- [x] **17.1 and 17.2 still hold:** their fixtures pass, and the existing cases, rubrics and reports load unchanged.
  Evidence: engine, scripts and golden tests pass; `replay --check --against origin/main` 6 of 6.
- [x] **Migration:** 0066 applies to a database with published workflows and templates. They read as "Not evaluated" and can still be published.
  Evidence: applied to the dev database; `test_migrations.py`. Older publications read as "Not evaluated" (API tests).
- [ ] **End to end:** `publish-gate.spec.ts` passes in CI on the fake stack.
  Passed locally. Not run in CI: nothing is pushed.
- [ ] **Local gate:**
  - `pytest` for `engine`, `store`, `tools`, `worker`, `api` (from its own folder) and `scripts`;
  - never `packages/sandbox/tests` as a whole: its sweep test deletes the dev stack's sandboxes;
  - `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and the schema export with no diff;
  - in `web/`: `pnpm lint`, `pnpm typecheck`, `pnpm test` and `pnpm test:e2e`.
  All pass except: 4 worker tests and 1 error that were red before the branch, one load-flaky worker test, and `pnpm test:e2e` locally (563 passed after a rerun with one worker, 17 failed: most also fail in CI on `main`; 2 were the runs table at 1024 px: an older layout bug that the long run names and repository of this branch's own tests (`web/e2e/gate.ts`) triggered, fixed since. The full suite has not been run again after that fix. Run again on the fake stack at d91799ac's code, one worker: `layout.spec.ts` "runs", "runs, with a run's menu open" and the wide-row test at four widths, 12 passed; `publish-gate.spec.ts` and the golden a11y and layout tests, 11 passed; `runs-page.spec.ts` and the a11y tests that open the runs list, light and dark, with the keyboard tests, 34 passed and 3 skipped by design (the drawer on wide screens). `a11y.spec.ts` "a run's graph, a selected node and an event's payload" (desktop-1440, dark) passed 4 of 5 repeats: not an accessibility violation. The console kept one map item `Running` although the run had recorded its end: two items finishing at once stored seq 16 before seq 15, and the event stream, which reads `seq >` the last one sent, never sends the late one. That code is the same on `main`.)

## Manual / demo checks

- [x] **Real refusal on Copilot** (the "Done when"), on the local stack:
  1. Create a workflow from "Generate docs". Add three cases: one with a judge floor, one sealed.
  2. Evaluate it and publish it as a template.
  3. Cut the writer's instructions to one sentence per module, as in 17.2, and evaluate.
  4. Publishing is refused, and the worse cases are named. The sealed one shows only its name and result.
  5. Restore the prompt, evaluate, and publish.
  Evidence: findings.md, "The refusal".
- [x] **Read the runs:** open one run of each version in the console and read it step by step. The agents received the input, repo and commit of the case.
  Evidence: the events of one evaluation run of versions 1 and 2 read through the API, not in the console's screen: the case's commit, a weak page of 177 bytes against 2976. The events do not hold the prompt.
- [x] **False refusals:** 10 evaluations of an unchanged version on Copilot, at most 1 refused. The numbers are in `findings.md`, whatever they are.
  Evidence: 0 of 10, findings.md.
- [x] **Override:** publish a refused version with a reason, then find the reason in the history and the audit log.
  Evidence: template history and audit log, findings.md.
- [x] **Case from a real run:** save one from a finished run, evaluate with it, and check that it passes on the version it came from.
  Evidence: passed on version 6.
- [x] **Built-in template:** change one instruction of "Generate docs" on a scratch branch. `replay --check` names its cases. Revert.
  Evidence: named `docs-gildedrose` and `docs-sampleproject`, reverted.
- [ ] **Screens** at 375 and 1440 px, light and dark: the cases sheet, both publish dialogs in every state of the gate, and the run dialog. Keyboard only, once.
  Not complete: the cases sheet, the case form and a refused publish-as-template sheet were looked at at 375 and 1440 px in light and dark (the refusal from a stubbed gate answer). Not every gate state or the composite dialog by eye; `layout.spec.ts` and `a11y.spec.ts` cover them. One keyboard pass on the refusal sheet.

## Merge criteria

- [ ] All automated checks pass locally and in CI. Any that did not run are named in the PR (lesson 28).
- [x] The real refusal and the false refusal rate are written in `findings.md`, with costs.
  Evidence: findings.md.
- [x] Every built-in recording has its workflow hash, from a live Copilot run.
  Evidence: live Copilot runs.
- [x] `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` finds nothing.
  Evidence: no match.
- [x] tech-stack, its decisions log, the reworded 17.3 roadmap row, the runbook, the security model and `CHANGELOG.md` are updated in the same PR.
  Evidence: in this branch.
- [ ] The PR says plainly that a person can override the gate, and that deleting a case is a way around it that is only audited.

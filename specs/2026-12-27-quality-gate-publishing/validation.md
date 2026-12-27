# Validation: Quality gate on publishing

## Done when (from roadmap)

> A prompt change that lowers a template's score is refused at publish, naming the cases that got worse

In checkable terms, on a workflow published as a template with golden cases:

- a version with a weakened prompt is refused by `POST /workflows/{id}/template` with `scored_worse`, and the dialog names each worse case with its result before and after;
- the same change to a built-in template fails CI, naming the cases.

## Automated checks

- [ ] **Gate rule:** the fixture covers every row of the requirements' table, 1 of 3 and 2 of 3 worse runs, a case that failed before too, and a changed case.
- [ ] **Both publish routes** refuse and allow by that rule. A case changed at the same moment as a publish cannot slip past the check (Postgres test with two transactions).
- [ ] **Previous version:** the right one for a composite and for a template, also after an unpublish. Results older than 7 days, or from another provider, case or rubric, are not reused.
- [ ] **Override:** refused with no reason and before any evaluation. Otherwise it is stored on the version and in the audit log.
- [ ] **Promotion:** a newer, highly rated version that is worse or not evaluated does not replace the current one. It does once its evaluation passes. A workflow with no cases behaves as before.
- [ ] **The job:** one worker finishes an evaluation without blocking, and another run started meanwhile also finishes. After a restart in the middle, no finished case runs again. Cancel stops the current run.
- [ ] **Nothing is approved:** no `approvals` row, push or pull request from an evaluation, also with run records on in the workspace.
- [ ] **Evaluation runs stay out** of the runs list and its counts, the Inbox, promotion evidence, cost baselines, edit share, the Architect's metrics and its run search.
- [ ] **Sealed cases do not leak.** A case holds a unique marker in each hidden field. The marker is in none of these:
  - any agent's request, the judge's included, and any tool answer;
  - the sandbox's files and environment;
  - the Architect's context and tools;
  - every API response about the workflow, its cases, evaluations and runs;
  - the audit log and the worker's logs.
- [ ] **What agents receive:** the request of an agent in an evaluation run equals that of an ordinary run on the same input. Nothing says that it is a test.
- [ ] **Private repos:** the token is not in the arguments, the logs or an error message.
- [ ] **Case from a run:** no expectation is ticked in the proposal, and nothing is stored before the person saves.
- [ ] **Built-in guard:** a changed instruction with the old recording fails; a new default field in the schema does not; a recording worse than `main`'s baseline fails, and passes with an accepted reason.
- [ ] **17.1 and 17.2 still hold:** their fixtures pass, and the existing cases, rubrics and reports load unchanged.
- [ ] **Migration:** 0066 applies to a database with published workflows and templates. They read as "Not evaluated" and can still be published.
- [ ] **End to end:** `publish-gate.spec.ts` passes in CI on the fake stack.
- [ ] **Local gate:**
  - `pytest` for `engine`, `store`, `tools`, `worker`, `api` (from its own folder) and `scripts`;
  - never `packages/sandbox/tests` as a whole: its sweep test deletes the dev stack's sandboxes;
  - `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and the schema export with no diff;
  - in `web/`: `pnpm lint`, `pnpm typecheck`, `pnpm test` and `pnpm test:e2e`.

## Manual / demo checks

- [ ] **Real refusal on Copilot** (the "Done when"), on the local stack:
  1. Create a workflow from "Generate docs". Add three cases: one with a judge floor, one sealed.
  2. Evaluate it and publish it as a template.
  3. Cut the writer's instructions to one sentence per module, as in 17.2, and evaluate.
  4. Publishing is refused, and the worse cases are named. The sealed one shows only its name and result.
  5. Restore the prompt, evaluate, and publish.
- [ ] **Read the runs:** open one run of each version in the console and read it step by step. The agents received the input, repo and commit of the case.
- [ ] **False refusals:** 10 evaluations of an unchanged version on Copilot, at most 1 refused. The numbers are in `findings.md`, whatever they are.
- [ ] **Override:** publish a refused version with a reason, then find the reason in the history and the audit log.
- [ ] **Case from a real run:** save one from a finished run, evaluate with it, and check that it passes on the version it came from.
- [ ] **Built-in template:** change one instruction of "Generate docs" on a scratch branch. `replay --check` names its cases. Revert.
- [ ] **Screens** at 375 and 1440 px, light and dark: the cases sheet, both publish dialogs in every state of the gate, and the run dialog. Keyboard only, once.

## Merge criteria

- [ ] All automated checks pass locally and in CI. Any that did not run are named in the PR (lesson 28).
- [ ] The real refusal and the false refusal rate are written in `findings.md`, with costs.
- [ ] Every built-in recording has its workflow hash, from a live Copilot run.
- [ ] `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` finds nothing.
- [ ] tech-stack, its decisions log, the reworded 17.3 roadmap row, the runbook, the security model and `CHANGELOG.md` are updated in the same PR.
- [ ] The PR says plainly that a person can override the gate, and that deleting a case is a way around it that is only audited.

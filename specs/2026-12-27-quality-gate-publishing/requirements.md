# Quality gate on publishing

Roadmap phase: 17.3
Branch: plan/17.3-quality-gate-publishing

## Context

17.1 and 17.2 can score a run, but nothing acts on a score. Publishing a workflow only checks that the version can run, so a worse prompt reaches every caller and every teammate who starts the template.

- **Depends on (done):** 17.1 and 17.2 (cases, checks, scores, judge), 6.6 (composites), 9.9 (promotion), 15.2 (published templates), 12.2 (`runs.base_sha`, saved branches).
- **Unblocks:** 17.4 (Evals page, which reads the results stored here), 17.5 (model replay), and Milestone 16, whose templates ship with golden cases.
- **Principles:** 3 (an evaluation never approves a gate), 5 (repo content is data), 6 (overrides and case changes are audited), 8 (no result is "not evaluated", never 0).

**User's choices.** All four extras are in: built-in template guard, judge for team workflows, promotion gated too, and a case made from a run. The gate refuses on a confirmed drop, and a person can override it with a reason. This softens the roadmap's "cannot be published", so its row is reworded.

**What reading the code showed.**

- A version can be offered in three ways: "Publish" (composite), "Publish as template", and automatic promotion. Built-in templates are a fourth: they are published by merging.
- `GoldenCase` accepts only a built-in template, and cases are files in `evals/`, which the images do not hold.
- A worker takes one job at a time. An evaluation that waited for its own runs would block forever.
- Golden repos are read anonymously. A team's repos are often private.
- The judge refuses a repo with more than 200 KB of text. Most team repos are larger.
- With run records on, a report-only run gets an extra `run_record.gate`, which a case would count as an unplanned pause.
- Finished runs feed cost baselines, promotion evidence, edit share and the Architect's run search. Evaluation runs would distort all of them.

## Scope

### In scope

**Cases of a workflow.** Up to 20 per workflow, stored in the database. Same checks as 17.1, without `template` and `parameters`: a case runs the version as saved. Added by uploading a JSON file or from a run. Every add, replace and delete is audited.

**Sealed cases.** `sealed` is chosen when a case is added and cannot be undone. The API then returns only its name, its result and its runs: never what it expects, which checks failed, or the judge's reasons. No case, sealed or not, is given to an agent, a tool, a sandbox or the Architect.

**Rubric.** A workflow can store one rubric (17.2's format), so its cases can set `min_judge`. A case on a large repo names the files the judge reads (`judge_reads`, globs), and the judge is told that it sees a selection.

**Evaluation.** A person starts it for one version and sees the number of runs and the cost limit first. The worker runs the cases one by one, plus the previous published version on any case it has no usable result for. It can be cancelled.

**The gate**, for "Publish" and "Publish as template":

| Situation | Publish |
|---|---|
| No cases, or nothing published before | Allowed. Shown as "Not evaluated" when there are no results |
| Cases exist and this version has no complete evaluation | Refused: `not_evaluated` |
| A case could not be judged | Refused: `evaluation_incomplete`, naming it. It can be retried or overridden |
| A case is worse, and still is after two more runs | Refused: `scored_worse`, naming each case with before and after. It can be overridden |
| Otherwise | Allowed |

- **Worse** means that the case passed for the previous version and now fails, or that its output score is lower. Trajectory and judge scores count only through the case's floors.
- **Confirmed** means worse in at least two of three runs.
- **Override** needs a reason (up to 500 characters). It is kept in the audit log and shown on the version. It is not offered before an evaluation.

**Promotion (9.9).** When a template is already offered, a newer version of a workflow with cases replaces it only if the gate allows it. Otherwise the current one stays, and the builder says why.

**Case from a run.** "Save as golden case" on a stopped run of a stored workflow. The repo, commit, input, stopping point and usual figures are filled in. Expected findings and files are listed **unticked**: a person ticks what is really right.

**Built-in templates.** A recording keeps a hash of the workflow it ran. CI fails when a template's workflow changed without a new recording, and when a case is worse than in `main`'s baseline, naming the cases. An accepted drop is written in the baseline with its reason.

**Screens.** A "Golden cases" sheet in the builder (cases, rubric, results), the gate's result in both publish dialogs, and the dialog on a run.

### Out of scope

- Scores over time and cost per passing case (17.4); comparing models (17.5).
- Going past a write gate, and workflows whose input is a Jira issue (17.6). Workflows whose input is a spec file: a later phase.
- Cases with template parameter values. The values saved in the version are used.
- Gating skills, tools and prompts, which have their own publish.
- Evaluating automatically on save or on a schedule (18.1).
- Who may override: there are no users or roles yet.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| What refuses | A confirmed drop in pass/fail or output score | User's choice. One unchanged case had judge scores from 0.67 to 0.92 in 17.2; comparing them directly would refuse at random. |
| Override | With a reason, audited and shown | User's choice. A case can be wrong. |
| Previous version | Composite: the latest published. Template: the last one offered, even if since unpublished | Unpublishing must not reset the bar. |
| Previous version's results | Reused for 7 days with the same case, rubric and provider, else run again | A model changes over time; the new version must not be blamed for it. |
| How it runs | A leased job that takes one step at a time and gives the worker back between steps | One worker is enough, and people's runs go in between. |
| Where it runs | The team's own workspace, trigger `evaluation`, left out of lists, counts, Inbox, statistics and the Architect's search | The version's skills, tools and called workflows live there. |
| Checked where | Inside the publish transaction, with the workflow locked | A case cannot change between the check and the publish. |
| Expectations from a run | Never ticked by default | The runbook's rule: a case copied from an answer only proves that the answer does not change. |
| Changing or deleting cases | Allowed and audited; the publish dialog lists the changes since the last publish | User's choice. It is the visible way around the gate. |
| Judge floors (added after the real refusal) | The console says how many cases set one, "Save as golden case" proposes 0.6 when there is a rubric, and a refused case shows the floor it did not reach. A sealed case's floor is neither counted nor shown | User's request. Only the case with a floor caught the weak prompt. It informs and does not block. |
| Citing files in "Generate docs" (added after the measure) | The instructions ask for the full path from the repository root | User's request. It was the cause of the sealed case's first-run failures; measured in findings.md. |

## Open questions

- **False refusals.** Measured in the build. If more than 1 evaluation in 10 of an unchanged version is refused, the previous version is also run three times on a worse case, and the measure is repeated.
- **Size.** This is larger than 17.1 or 17.2. If it must be split, groups 1 to 5 of the plan meet "Done when" alone; groups 6 and 7 can follow in a second PR.

# Evals page

Roadmap phase: 17.4
Branch: plan/17.4-evals-page

## Context

17.1 to 17.3 score runs and stop a worse version from being published. The results can only be read one version at a time: in the publish dialog, or in a file in git. Nobody can see whether a template gets better or worse, or what a good result costs. This phase adds an **Evals page**: score and cost per passing case, version by version, for the team's workflows and for the built-in templates.

- **Depends on (done):** 17.1 and 17.2 (cases, scores, judge, baselines), 17.3 (stored evaluations, sealed cases, gate records), 15.2 (published templates).
- **Unblocks:** 17.5 (two models side by side, on the same figures), 20.5 and 20.6 (cost per accepted change), and Milestone 16, whose templates show their scores here.
- **Principles:** 5 (case and judge text is data), 6 (cost is visible), 7 (small steps), 8 (calm UI, truthful numbers: what was not measured is empty, never 0).

**User's choices.** Team workflows and built-in templates. Two small hand-made charts above a table, with no chart library. On top of the usual tests: a real run on the local stack, figures checked by hand, and browser tests.

**What reading the code showed.**

- `evaluation_results` already holds the status, score, judge's verdict and cost of every evaluated run of a team workflow, by version. **No migration is needed.**
- A built-in template's results are only in `evals/<template>/baseline.json`. Each recording overwrites it, and the API image does not contain `evals/`.
- Git holds three baselines per template (17.1, 17.2, 17.3). The first two have no workflow hash. Only `docs.py` changed between them and now, so the missing hashes can be computed from the old code.
- A built-in template has no version number, and one template gives several workflow hashes: "Audit" has a different one for each choice of checks.
- A case that got worse is run up to three times. Adding up those runs would make a bad version look three times as expensive.
- A version published before its first evaluation is only ever measured as the "previous" side of a later one.

## Scope

### In scope

**Figures** (pure functions, one definition for both kinds). For one version and one provider:

| Figure | Definition |
|---|---|
| Result of a case | The `typical` one of its runs, as the gate takes it (the middle one of three) |
| Passing | Cases passed, of all cases: "2 of 3" |
| Score | Mean output score of the cases that could be judged |
| Cost per passing case | Each case's mean run cost, added up (failed cases included), divided by the cases that passed |
| Judge, trajectory | Mean of the cases that have one, sealed cases left out; shown in the table, not in the charts |

- A run that could not be judged (`error`) counts in no score and no cost. The row says "1 not judged".
- No case passed: cost per passing case is "—" with "No case passed", never 0 or infinity.
- A run with no price makes the cost a lower bound ("≥ $0.004"). With no price at all it is "—".
- The judge's own cost is never added. It is shown apart where it is known.

**Team workflows.** Every workflow with a golden case or an evaluation. A version's cases are those of the newest completed evaluation that measured it, as the new or the previous side. A case reused from an earlier evaluation takes its result from there (same case, rubric and provider).

**Built-in templates.** A new file `evals/<template>/history.json` gets one entry per recording. `--update-baseline` adds the entry, and the API image ships only these files. An entry has the date, commit, provider, model and, per case, status, scores, cost, hashes and the reason of an accepted drop. It holds no finding, path or judge's reason. The three baselines in git become its first entries. A row is one recording, named by its date, and says when its workflow is the same as in the row before.

**Comparable or not.** When the cases or the rubric differ from the version before, the row says "Cases changed" or "Rubric changed", and the chart breaks its line there. Providers are never mixed: the page shows one at a time, with a choice when there are several.

**API.** `GET /evals`, `GET /evals/workflows/{id}` and `GET /evals/templates/{id}`, read only.

**Screens.**

- **Evals** in the sidebar (`/evals`): one list of templates and workflows with the latest version, its score and change, passing cases, cost per passing case and when it was evaluated. A workflow with cases and no results reads "Not evaluated".
- **One page per workflow or template:** the latest figures, two small charts (score, cost per passing case), and a table of versions. A version opens to its cases, with their runs, floors not reached and, for a team workflow, how it was published ("Published with an override" and the reason).
- A "Scores over versions" link from the builder's "Golden cases" sheet.

### Out of scope

- Starting an evaluation, or editing cases, from this page: it links to the builder (17.3).
- Comparing two models or providers side by side (17.5).
- Storing golden runs started on the local stack or the nightly's results. Only recordings are history.
- The Architect's evaluation metrics. tech-stack's 9.10 section points to 17.4 for them, but the roadmap row does not ask for them. That line is corrected.
- Alerts when a score drops, scheduled evaluations (18.1), export.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Whose scores | Team workflows and built-in templates | User's choice. The built-in ones are what most people start, and Milestone 16 adds more of them. |
| Built-in history | A committed file per template, shipped in the image | User's choice. It is reviewed in the PR with the baseline, and needs no table or import. |
| Identity of a built-in version | The recording's date. "Same workflow" when the cases two entries share have equal workflow hashes | One template has several hashes, so no single one names a version. |
| Charts | Two small SVG charts in one component of ours, neutral colours | User's choice. Colour means status only, and two scales on one chart mislead. The table holds every value, so the chart is not the only way to read them. |
| Cost per passing case | Mean cost per case, not the sum of all runs | The gate's extra runs are its own cost, not the template's. |
| Failed cases in the cost | Counted | What one good result costs includes the attempts that gave none. |
| Where figures are computed | In the engine, returned by the API. The web only formats them | One tested definition, used again by 17.5. |
| Result of a case | `typical`, as in the gate | The page and the publish dialog must not disagree on a version. |
| Sealed cases | Shown through `evaluation_shown`: name, result and runs. Counted in the version's figures, left out of the judge's and the trajectory's means, with no floor shown | 17.3's contract. A sealed case's cost is already readable on its run. |
| Evaluations counted | Completed ones only | A cancelled evaluation measured part of its cases. |

## Open questions

- **Few points at first.** Built-in templates start with three recordings each, all at 100%, so their score line is flat. The cost line already moves ($0.0037 to $0.0063 per passing case for Audit).
- **Roadmap "Next up" line.** It still names Milestones 9 and 14, which are fully planned. It asks for its own PR, so this phase does not change it.

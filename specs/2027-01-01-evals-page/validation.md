# Validation: Evals page

## Done when (from roadmap)

> The Evals page shows a template's score and cost per passing case across its versions

In checkable terms:

- a workflow published as a template, with at least two evaluated versions, shows the score and cost per passing case of each, in the charts and in the table;
- "Generate docs" and "Audit codebase" show the same for each of their recordings.

## Automated checks

- [ ] **Figures:** every row of `schemas/fixtures/eval-figures.json` holds. Three runs of one case do not triple its cost, and a figure that could not be made is empty, never 0.
- [ ] **Same answer as the gate:** for one evaluation, a case's result on the page equals the one in the publish dialog.
- [ ] **Store (Postgres):** the cases listed in group 3 of the plan.
- [ ] **History file:** a recording adds one entry and changes none. `replay --check --against origin/main` fails when an old entry was edited, or when the last one disagrees with the baseline.
- [ ] **Image:** the API built from the Dockerfile lists both built-in templates, and the image holds no case or recording from `evals/`.
- [ ] **API:** the three routes, unknown ids, another workspace's workflow, and a sealed case that shows only its name, result and runs.
- [ ] **Browser:** `evals.spec.ts`, plus axe and layout screenshots at 375, 768 and 1440 px, light and dark, for the list, detail, empty and error pages. No horizontal page scroll with 30 versions.
- [ ] **Local gate:**
  - `uv run pytest` for `engine`, `store`, `worker`, `api` (from its own folder) and `scripts`. Never `packages/sandbox/tests` as a whole: its sweep deletes the dev stack's sandboxes;
  - `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and both exports (schemas, OpenAPI) with no diff;
  - in `web/`: `pnpm lint`, `pnpm typecheck`, `pnpm test` and `pnpm test:e2e`.

## Manual / demo checks

- [ ] **Real run on Copilot**, on the local stack:
  1. Take a workflow made from "Generate docs" with three golden cases, one with a judge floor. 17.3's demo workflow can be used if it is still there.
  2. Evaluate a version and publish it as a template.
  3. Cut the writer's instructions to one sentence per module, save, and evaluate the new version.
  4. Open Evals. The new version shows fewer passing cases and another cost per passing case, and its worse case links to its runs.
  5. Open one of those runs in the console, and check that its cost is the one counted.
- [ ] **Figures by hand:** recompute the score and the cost per passing case of every version of that workflow with plain SQL on `evaluation_results`. They equal the page. The SQL and the numbers go in `findings.md`. The data must include:
  - a case run three times;
  - a case with no price;
  - a version where nothing passed. Make these last two with test rows if the real run gives none, and say so.
- [ ] **Built-in templates:** the page's figures for the three recordings of each template equal those in the baselines at the three commits.
- [ ] **Screens by eye** at 375 and 1440 px, light and dark, with the real data: list, team workflow, built-in template, a version opened to its cases. One pass with the keyboard only.

## Merge criteria

- [ ] All automated checks pass locally and in CI. Any that did not run are named in the PR.
- [ ] `findings.md` has the real run and the hand check, with costs.
- [ ] `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` finds nothing.
- [ ] tech-stack, design-language, roadmap row, runbook and `CHANGELOG.md` are updated in the same PR.
- [ ] The PR has the 1440 px light and 375 px dark screenshots of both screens.

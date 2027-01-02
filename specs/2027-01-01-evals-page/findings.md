# Findings: Evals page

Measured on 2027-01-01 on the local `agentic-dev` stack, with GitHub Copilot as the provider and
the GitHub App, against `pypa/sampleproject` at the cases' pinned commit. Costs are the platform's
estimates from its price table, in USD.

## The real run

A workflow `evals-demo-docs` ("Evals demo: generate docs") in the Default workspace, made from the
spec of 17.3's demo workflow (itself made from "Generate docs"), with its rubric and three golden
cases: `docs-judged` (judge floor 0.6), `docs-plain` and `docs-sealed` (sealed). It stays in the
workspace, with version 1 published as the template "Evals demo docs".

| | Version 1 | Version 2 (writer cut to one sentence) |
|---|---|---|
| Passing | 3 of 3 | 2 of 3 |
| Score | 100 % | 100 % |
| Judge (reported) | 89 % | 39 % |
| Cost per passing case | $0.00272132 | $0.00155650 |
| Judge's calls, not counted above | $0.108369 | $0.098611 |

- `docs-judged` failed twice on version 2, with the judge at 33 % under its floor. The page shows
  it as the worse case, with both runs linked.
- The two runs cost $0.00062654 and $0.00058624 (`GET /runs/{id}`). The page counts their mean,
  $0.00060639, which equals them. The console shows each as "<$0.001".
- The cheaper version is the worse one: cost per passing case fell while one case stopped passing.
  The score does not move, because only the judge saw the thinner pages.
- The judge cost about thirty times the runs it read.
- One of the two runs was read event by event: the module agent was given the one-sentence
  instruction, listed the files, read no source file and wrote one sentence; the writer wrote and
  committed two small pages. The phase changes nothing an agent receives.

## Figures by hand

The latest completed evaluation of each version and case, the typical run (the lower middle one),
the mean cost of a case's runs, added up and divided by the cases that passed:

```sql
WITH r AS (
  SELECT er.version, er.case_id, er.status, er.score,
         (er.result->'usage'->>'cost_usd')::float8 AS cost,
         dense_rank() OVER (PARTITION BY er.version, er.case_id ORDER BY e.created_at DESC) AS k
  FROM evaluation_results er JOIN workflow_evaluations e ON e.id = er.evaluation_id
  WHERE er.workspace_id = :'ws' AND er.workflow_id = :'wf'
    AND e.status = 'completed' AND er.status <> 'error'
), c AS (
  SELECT version, case_id, count(*) AS runs,
         (array_agg(status ORDER BY (status = 'passed'), score))[(count(*) + 1) / 2] AS status,
         (array_agg(score ORDER BY (status = 'passed'), score))[(count(*) + 1) / 2] AS score,
         avg(cost) AS cost
  FROM r WHERE k = 1 GROUP BY version, case_id
)
SELECT version,
       count(*) FILTER (WHERE status = 'passed') AS passing,
       count(*) AS total,
       max(runs) AS most_runs,
       avg(score) AS score,
       sum(cost) / nullif(count(*) FILTER (WHERE status = 'passed'), 0) AS cost_per_passing_case
FROM c GROUP BY version ORDER BY version;
```

Real data. The SQL and the page give the same figures for every version (to the eighth decimal,
up to rounding):

| Workflow | Version | Passing | Score | Cost per passing case |
|---|---|---|---|---|
| `evals-demo-docs` | 1 | 3 of 3 | 1.0 | 0.00272132 |
| `evals-demo-docs` | 2 | 2 of 3 | 1.0 | 0.00155650 |
| 17.3's `generate-docs` | 1 | 3 of 3 | 1.0 | 0.00199259 |
| 17.3's `generate-docs` | 2 | 2 of 3 | 1.0 | 0.00144783 |
| 17.3's `generate-docs` | 3 | 3 of 3 | 1.0 | 0.00168779 |
| 17.3's `generate-docs` | 4 | 3 of 3 | 1.0 | 0.00186811 |
| 17.3's `generate-docs` | 5 | 3 of 4 | 1.0 | 0.00083864 |
| 17.3's `generate-docs` | 6 | 4 of 4 | 1.0 | 0.00161805 |

The real data has no case run three times in a version's latest evaluation, no case without a
price and no version where nothing passed. These were made with **test rows**: inserted into the
stack's database in one transaction, read by the SQL and by the page's own code
(`workflow_histories` and `workflow_versions`, in the API container), then rolled back.

| Test rows | Passing | Score | Cost per passing case |
|---|---|---|---|
| Version 1: one case run three times (failed 0.5, passed 1.0, failed 0.75), one with no price | 2 of 3 | 0.916667 | 0.0035, marked partial |
| Version 2: nothing passed | 0 of 3 | 0.25 | none |

Both gave the same figures as the SQL.

## Built-in templates

Recomputed from `baseline.json` at `dd2b576c`, `1d47c457` and `3a3c93a6`; the page's three
recordings of each template match:

| Template | Passing | Cost per passing case, oldest first |
|---|---|---|
| Generate docs | 2 of 2 each | 0.00208617, 0.00221235, 0.00251699 |
| Audit codebase | 4 of 4 each | 0.00633901, 0.00373788, 0.00628978 |

The API image holds only the two `history.json` files from `evals/`.

## Screens

List, team workflow, built-in template and an opened version, at 1440 and 375 px, light and dark:
no horizontal page scroll and no console error. By keyboard only: the list's link, a version's
button and a run's link are reached with a visible focus and open with Enter.

## Browser tests

Run on 2027-01-02 with the stack in fake mode (`AGENTIC_RUNTIME=fake AGENTIC_GITHUB=fake
CLAUDE_KEY_CHECK=fake`), then restored: `evals.spec.ts` and the Evals tests of `a11y.spec.ts` and
`layout.spec.ts`, 21 of 21 passed at 375, 768, 1024 and 1440 px. The rest of the e2e suite was not
run.

After the sealed case was left out of the trajectory mean, version 1 of `evals-demo-docs` reads
93.8 % (the mean of its two open cases), and the score and cost figures above are unchanged.

## What only a real build and screen showed

- `next build` failed on `/evals`: the list reads the current time and had no Suspense boundary.
  Lint, type checks and unit tests all passed. Fixed.
- At 375 px the latest tiles' hints were cut off. Shortened.

## More real runs, on the finished code

Run on 2027-01-02 on the local stack at `13bada1b`, on Copilot, because the first real run came
before the last fixes, used "Generate docs" only and recorded no built-in template. Everything
stays in the stack.

**Recording a built-in template.** `golden_eval.py fast --no-build --update-baseline`: 3 of 3
passed ($0.02, and $0.133 for the judge). Both `history.json` files got one entry and no older one
changed. Cases that were not run kept their own `recorded_at`. `replay --check --against
origin/main` passed 6 of 6, and the page showed both entries after a rebuild.
`audit-planted-security` cost $0.0086 against $0.0012 in the recording before, with no wasted call,
so its trajectory fell from 100 % to 80 % and Audit's cost per passing case rose to $0.0090. The
model is Copilot's `auto`, which is probably why; the recording does not prove it.

**New evaluations.** The page equals the SQL above for all five versions:

| Workflow | Version | Passing | Score | Cost per passing case |
|---|---|---|---|---|
| `evals-demo-docs` | 3 (version 1 restored) | 3 of 3 | 1.0 | 0.00237760 |
| `evals-demo-audit` | 1 (published as a template) | 2 of 2 | 1.0 | 0.01640658 |
| `evals-demo-audit` | 2 (security reviewer told to read the README only) | 1 of 2 | 0.928571 | 0.02157101 |

`audit-planted` scored 0.857 in both runs of version 2, and the gate answers `scored_worse`. This
is the first real drop of the output score on the page; the docs demo only lost a judge floor.

**Past the approval.** Golden cases stop at their gate, so an ordinary "Generate docs" run on
`KsiProgramming/GildedRoseKata` (run `bb8dbe7e`) was read at its gate, approved, and opened
[pull request 40](https://github.com/KsiProgramming/GildedRoseKata/pull/40) with the three pages
under `docs/`. It is not merged. The run is not counted on the Evals page.

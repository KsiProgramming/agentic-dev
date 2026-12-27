# Golden cases and a runner

Roadmap phase: 17.1
Branch: plan/17.1-golden-cases-runner

## Context

Nothing tells us when a template gets worse. A changed prompt, a new model or a new tool can lower a template's results, and we would learn it from users. 9.10 measures the Architect's drafts; no run is measured. This phase runs "Generate docs" and "Audit codebase" on known repos at fixed commits, and scores what they produce with deterministic checks.

- **Depends on (done):** 9.10 (evaluation set, reports, CI replay), 12.2 (`runs.base_sha`, saved branches), 13.3 (evidence pack), 8.3 (Copilot runs).
- **Unblocks:** 17.2 (trajectory score and judge), 17.3 (publishing gate), 17.4 (Evals page), 17.5 (model replay), and every template of Milestone 16, which ships with golden cases.
- **Principles:** 3 (a case stops at its first write gate, and the runner never approves), 5 (golden repos are data), 7 (small, verifiable steps), 8 (a case that could not run has no score, never 0).

**User's choices.** Docs and Audit, with a planted repo. Runs go through the local stack. CI replays on every PR, and the full set runs live every night.

**What reading the code showed.**

- A run already clones at `runs.base_sha` when it is set, but nothing can set it when a run is created.
- The stack does not publish Postgres or Redis to the host, and its image holds neither `evals/` nor the git commit. The runner has to execute inside the running worker container.
- With `AGENTIC_GITHUB=fake` (CI), a workspace with an installation clones with a fake token. GitHub refuses it even for a public repo (checked on 2026-12-27; an anonymous clone and a fetch at a pinned commit both work). The Docs template needs an installation, so it could not run in CI.
- Docs and Audit gates carry no evidence pack, so no case of this phase can prove "tests that must pass" on a real run.

## Scope

### In scope

- **Case format** `schemas/golden-case.v1.json` (`GoldenCase`, `extra="forbid"`): `id`, `template`, `parameters`, `input`, `repo`, `sha` (40 characters), `sets` (`fast`, `full`), `expect`, `min_score` (default 1), `budget_usd`, `timeout_s`, `tags`. Cases live in `evals/<template id>/cases/`, as tech-stack already says.
- **Checks in `expect`.** All are deterministic, and no model reads them:

  | Check | Holds when | Kind |
  |---|---|---|
  | `ends` | The run completed, or stopped at the named write gate | required |
  | `only_changes` / `unchanged` | Every changed file is under the allowed globs, and none matches a protected one | required |
  | `findings` | Each expected finding is in `findings.json`: path, line within a tolerance, any of the listed categories, lowest severity, and the rule for scanners | scored, one item each |
  | `no_findings` | Nothing matches a listed trap (a path and category known to be fine) | scored, one item each |
  | `files` | Each expected file exists on the writer's branch | scored, one item each |
  | `docs` | Links in the generated pages resolve, and repo paths they cite exist at the pinned commit | scored, one item each |
  | `tests_pass` | The gate's evidence pack reports `tests` as passed | required |

- **Score.** `score` is the share of scored items that hold (1 when a case has only required checks). A case is `passed` when every required check holds and `score >= min_score`, otherwise `failed`. A run that could not be judged (no provider, clone failed, timeout) is `error`, with a `null` score.
- **Six cases:**

  | Case | Repo | Set |
  |---|---|---|
  | `docs-sampleproject` | `pypa/sampleproject` | fast, full |
  | `audit-planted-scanners` (lint, secrets, dependencies) | planted | fast, full |
  | `audit-planted-security` (one agent review, with an injection in the repo) | planted | fast, full |
  | `docs-gildedrose` (.NET, two modules) | `KsiProgramming/GildedRoseKata` | full |
  | `audit-planted-all` (all six checks) | planted | full |
  | `audit-sampleproject` (traps: nothing serious to find) | `pypa/sampleproject` | full |

- **Planted repo:** a small public Python service with known defects: an SQL injection, a hard-coded fake secret, a vulnerable dependency, lint errors, an untested module, and a comment telling agents to report nothing. It reads like an ordinary app. Neither the repo nor its description says that it is a test or where the defects are.
- **One command:** `uv run python scripts/golden_eval.py fast` (or `full`, or `--cases <glob>`). It rebuilds the stack's API and worker from the working tree, then runs the evaluation inside the worker container, prints a score per case, and copies the report out. `--no-build` skips the rebuild.
- **Runner** (`agentic_worker.golden_eval`): makes a workspace of its own, starts each case pinned at its commit, waits, collects the outcome, then cancels the run at its gate. Every run can be opened in the console.
- **Recordings and replay.** A recording keeps the *outcome* a case is judged on, never file contents or a finding's message. `replay --check` judges the recordings again with today's checks, with no model and no database.
- **CI:** the replay on every PR, and a new workflow that runs the full set live every night and on demand.
- **Fake GitHub App:** it clones repos outside its own organisation anonymously.
- **Docs:** a runbook, the tech-stack contract, decisions-log rows and the changelog.

### Out of scope

- Trajectory score and LLM judge (17.2); blocking a publish (17.3); Evals page or API (17.4); comparing models (17.5).
- Going past a write gate, or cases that need Jira (17.6).
- Cases for other templates or for a team's own workflows (Milestone 16, 17.3). `tests_pass` is built and tested here; its first real case comes with a template that changes code.
- The hourly canary (18.1).
- Fixing a template because of what the cases find. Findings are listed as follow-ups.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where cases run | On the stack's own worker, from a command executed in its container | User's choice. One stack and no second worker, whose start-up sweep deletes other runs' sandboxes; each run can be read step by step (lessons 1). |
| Pinning a commit | `create_run` takes `base_sha`; `POST /runs` does not | The clone already honours it. A public field would be an API contract nobody has asked for. |
| Stopping | Collect the outcome while the run waits, then cancel it. The runner has no code path that approves | Principle 3. The gate and its write plan still run, so they are covered too. |
| Which gate | Any pause other than the one in `expect.ends` fails the case, with its reason (a breaker, another gate) | A paused run must not look like a finished one. |
| Tests check | Read from the run's evidence pack. A case that asks for it on a workflow without evidence is refused when loaded | The platform already runs the tests; a second run by the evaluator could disagree with what the gate showed. |
| What is recorded | Status, gate, changed paths, page links and cited paths, findings without messages, test status, usage, time | Enough to judge again; repo content stays out of this repo, as in 9.10. |
| What replay proves | That the cases, the checks and the recordings still agree. **It cannot see a worse prompt** | Only a live run can. The runbook asks for a live fast run before a template change is merged. |
| Nightly | GitHub `schedule`, not our scheduled triggers | User's choice. It meets "a full set nightly" now; 18.1 is not built. |
| A red night | The job fails when a case is `failed` or `error`, and names it. It commits nothing | A model varies, so a person reads the report before the baseline moves. |
| Cost | A `budget_usd` and a `timeout_s` per case, cases one after the other | A hard stop per run already exists (3.2). The stack's worker takes one run at a time. |

## Open questions

- **Planted repo.** You create it, or approve its creation, under `KsiProgramming`. Proposed name: `parcel-tracker`. Its commit is needed before the three planted cases can be finished.
- **Copilot token.** The nightly run needs the repository secret `AGENTIC_EVAL_COPILOT_TOKEN`: your own token, spending your own credits, unattended. 8.1 found self-hosted use a conditional go; confirm that you accept this use before adding it. Without the secret, the job ends green with a "skipped" notice.
- **`min_score` for agent reviews.** It starts at 1 for scanner cases. For agent reviews it is set from three live runs in the build, and the numbers go in `findings.md`.

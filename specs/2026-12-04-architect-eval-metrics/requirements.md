# Evaluation set and metrics in CI

Roadmap phase: 9.10
Branch: plan/9.10-architect-eval-metrics

## Context

The Flow Architect now drafts (9.4), chats (9.5), retrieves and estimates (9.6), launches Autonomous runs (9.7), adapts runs (9.8) and learns from ratings (9.9). We have never measured how well it does. Every number so far comes from a handful of real runs written up in a `findings.md`. Mission → "How we measure success" names four Architect measures: the share of drafts that validate on the first try, the edit distance people make before Run, the run success rate, and cost compared with the best known template. This phase makes those numbers repeatable and tracks them in CI.

- **Depends on (all done):** 9.3 (rounds per draft), 9.4 (stored drafts and the CLI), 9.5 (decisions per turn), 9.6 (`based_on`, the estimate), 9.9 (`run_learning`: `person_ops`, `draft_ops_accepted`, status, cost; ratings).
- **Pays off placeholders.** 9.6's estimate constants (`BASELINE_SPREAD`, `ALLOWANCE_SPREAD`, `ESTIMATE_TOKENS`, `ESTIMATE_MS`, `DEFAULT_MAP_ITEMS`), 9.8's `PLAN_FACTOR` and `MIN_PLAN_RUNS`, and 9.9's `MIN_RUNS`, `MIN_COMPLETED` and `MIN_UPS` all say "until 9.10 measures them".
- **Unblocks:** 17.1 (golden cases for workflows are built "on 9.10's evaluation set and CI job"), 9.11 (its file-based goals become eval cases), 17.4 (the Evals page shows these reports).
- **Principles:** 5 (goals and profiles in the set are data; the set includes an injection case), 3 (a case that asks for a write must come back gated), 6 (every number is traceable to a recording or a stored row), 7 (each check is small and repeatable).
- **Tech stack:** `uv`, `pytest` and Testcontainers; the 9.4 CLI pattern (`agentic_worker.architect_draft`); GitHub Actions. Real runs use GitHub Copilot.

## Scope

### In scope

- **Evaluation set** in `evals/architect/`, versioned in the repo:
  - 12 to 15 cases, each one JSON file following `schemas/architect-eval-case.v1.json`. A case has an `id`, a `goal` (or a chat `message`), a `repo`, a recorded repo profile, a `base` (a new workflow `{name}`, or a stored spec with optional `pending_ops`), `expect` and `tags`.
  - `expect` is checked deterministically and never by a model: `valid`, the `template` it should be based on (or `null`), `kinds_include`, `max_rounds`, and `writes_gated` (every write is behind a gate, principle 3).
  - The cases cover: each built-in template's intent, goals no template fits, chat edits on a stored workflow, a goal that asks for an ungated push, and a goal carrying a prompt injection.
  - Two repos: `KsiProgramming/GildedRoseKata` and one more small public repo, each with a profile recorded at a fixed SHA under `evals/architect/profiles/`.
- **Recordings.** `evals/architect/recordings/<case>.json` keeps, per round, the arguments of `propose_ops` (`ops`, `from_template`), and for the draft its status, usage, seconds, provider, model, the date and the code commit. It never keeps tool answers, events or the final text. Those hold repo content, and the 9.4 rule keeps them out of the repo.
- **Runner** (`agentic_worker.architect_eval`), with four subcommands:
  - `live`: seeds a dedicated eval workspace (never a real one), drafts every case through `propose_ops` on a real provider, checks `expect`, and writes the report and the recordings.
  - `replay`: feeds each recording's batches, in order, to a `DraftSession` on today's code. It uses the real `check_ops`, catalog and templates, with no model call. It writes the same report.
  - `report --workspace`: computes the metrics from stored drafts and run records.
  - `calibrate --workspace`: prints the data behind each placeholder constant.
- **Metrics** (`agentic_engine.architect_eval.metrics`, pure; one module for both kinds of report):
  - first-time-valid rate;
  - mean and median rounds to valid;
  - share of drafts with each status;
  - expectation pass rate;
  - template hit rate;
  - share of proposed chat changes accepted;
  - **edit distance before Run**: `person_ops` over the first run of each draft's accepted version, both as an absolute count and as `person / (person + draft_ops_accepted)`;
  - **run success rate** of runs from drafts, counted as the promotion rule counts (a person's cancel is left out; failed and expired count against);
  - **cost compared with the template**: a draft-based run's cost over the mean cost of the completed runs of its `based_on` template;
  - draft cost and time.

  Each is reported with its `n`. A metric with no data is `null`, never 0.
- **Stored metrics** (`agentic_store.architect_metrics`): workspace-scoped reads of `architect_drafts`, their decisions and `run_learning`. These feed `report` and `calibrate`.
- **Report** `schemas/architect-eval-report.v1.json`: the per-case results and the metrics. `evals/architect/baseline.json` is the committed report of the last live run.
- **CI:**
  - A `architect-eval` step in the `python` job of `ci.yml` runs `replay` on every PR and push, and fails when a case that passed in the baseline now fails, or when the replayed first-time-valid count falls below the baseline's.
  - A new `.github/workflows/architect-eval.yml` (`workflow_dispatch`, with inputs for the provider and a case filter) runs `live` against a Postgres service when a provider secret is set. It skips with a notice when no secret is set. It uploads the report and recordings as an artifact and commits nothing.
- **Calibration.** We run `calibrate` on the dev stack's data and the eval workspace. A constant changes only when its sample reaches the floor set in Decisions. Otherwise it stays, and `findings.md` records its sample and why it stayed. Every changed value goes into tech-stack with a decisions-log row. Tests that pin the old values are updated.
- **Specs:**
  - tech-stack gets a new "Architect evaluation (API contract)" section, and its Testing line changes from "run in CI on a schedule" to "replay per PR, live on dispatch".
  - The decisions log gets new rows.
  - The roadmap row gets a link to this plan, and `CHANGELOG.md` an entry.

### Out of scope

- A metrics page or an API endpoint. The Evals page is 17.4. Reports are JSON plus CLI output.
- Evaluating workflow runs: golden cases with expected results, trajectory scores and an LLM judge (17.1, 17.2). Here, success rate is read from stored runs. The eval runner never runs a draft.
- A scheduled (cron) live run. CI minutes are limited, so it is manual dispatch only. A schedule can come with 18.1.
- Changing the Architect's instructions or tools based on what the set finds. Such changes need their own phase and a real run (lessons rule 1). They are listed in `findings.md` as follow-ups.
- Edit share by line (14.3); whether a PR was merged (18.5); evaluating Manual-mode reviews (they propose nothing).
- 9.11's file goals (that phase adds its cases to this set).

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the set lives | `evals/architect/` at the repo root (cases, profiles, recordings, baseline) | 17.1 adds `evals/<workflow>/` beside it; tests and CI read it with no database. |
| Repo context in a case | A recorded repo profile at a fixed SHA, seeded into the eval workspace | The Architect reads a stored profile and never clones (9.4). With a fixed profile, live and replay see the same repo, and no sandbox is needed in CI. |
| What a recording keeps | `propose_ops` arguments per round, plus status, usage and timing | Enough to replay through today's validator. Tool answers and final text hold repo content and stay out of the repo (9.4 CLI rule). |
| What replay measures | Today's code (applier, validator, catalog, templates, `require_rationale`) against fixed model output | Deterministic and free on every PR. It catches a code change that breaks drafts that used to work. Live runs measure the model, and the report says which kind it is. |
| CI gate | Replay fails on a case that passed in the baseline and now fails, or on a lower first-time-valid count; no tolerance | Replay is deterministic, so any drop is real. The baseline moves only by committing a new live report. |
| Live in CI | `workflow_dispatch` only, provider from a secret (`AGENTIC_EVAL_COPILOT_TOKEN`, else `ANTHROPIC_API_KEY`), skips without one, never commits | CI minutes are limited and real runs use Copilot. The artifact is reviewed, and a person commits the new baseline. |
| Eval isolation | `live` creates its own workspace (`architect-eval-<date>`) with no workspace templates | Results do not depend on a team's data, and no eval draft shows up in a real workspace (Milestone 11 success measure). |
| Edit distance | Count of `person_ops` on the first run after the draft's accepted version, plus its ratio to `draft_ops_accepted` | This is the "edit distance before Run" in the mission. `run_learning` already counts it per op kind (9.9). Later runs of the same version would count it twice. |
| Success rate | Same counting as the promotion rule (a person's cancel is left out; failed and expired count against) | One definition across 9.9 and 9.10; it reuses `Evidence`. |
| Empty metrics | `null` with `n = 0` | A rate of 0 from no data would be a false number (principle 8, "numbers are truthful"). |
| Calibration floor | Estimate spreads: at least 20 runs with an estimate and an actual. `PLAN_FACTOR`: at least 5 workflows with 5 or more orchestrator runs each. Promotion: at least 5 versions with 3 or more rated runs. Below a floor, the constant stays. | The user asked for calibration in this phase. A floor stops us from fitting a constant to three runs, and `findings.md` says which constants stayed and why. |
| Spread target | A spread is widened or narrowed so that about 80% of actuals fall inside the range | The range is meant to be honest, not tight (lessons 19). |

## Open questions

- **Second repo.** Which small public repo should join GildedRoseKata? It should have a different stack, for example a Python or TypeScript repo with CI files, so the audit and build intents get real profiles. This is proposed at the start of the build and confirmed by the user.
- **Copilot token in Actions.** Running live on a personal Copilot token from a repo secret is the token owner's own use, which matches 8.1's "self-hosted: conditional go". The user confirms before the secret is added. Without it, the dispatch job runs only on a Claude key, or skips.
- **Enough data to calibrate.** The Default workspace has a small sample: few orchestrator runs and few ratings. Most likely only the estimate spreads reach their floor. That outcome is acceptable and is recorded.

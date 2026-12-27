# Running the golden cases

A golden case runs one of our templates on a real repo pinned to a commit and judges what the run produced, so a change to a template, a prompt, a model or a tool shows up as a score. The set lives in [`evals/<template>/cases/`](../../evals/), with the recorded outcomes of the last live run (`recordings/`) and its report (`baseline.json`) beside them. The contract is in [`specs/tech-stack.md`](../../specs/tech-stack.md) → "Golden cases".

No model judges anything: every check is deterministic.

## What the PR check does not do

**The check that runs on every pull request does not measure prompt quality.** It replays the recorded outcomes through today's checks, with no model. It catches a change that breaks the cases, the checks or the recordings, and nothing else. A change to a template's instructions, tools or model passes it even if it makes the template much worse.

**Before you merge a template change, run the fast set live** (below) and compare the scores with the baseline.

## One command

The stack must be up, with agents on a real provider (`AGENTIC_RUNTIME=claude` in `.env`), and your Default workspace needs a connected GitHub Copilot account and, for the docs cases, the GitHub App.

```bash
uv run python scripts/golden_eval.py fast                  # three cases
uv run python scripts/golden_eval.py full                  # all of them
uv run python scripts/golden_eval.py full --cases 'audit-*'
```

It rebuilds the stack's `api`, `worker`, sandbox and egress-proxy images from your working tree and restarts `api` and `worker`, so what runs is what you have, then runs the cases on that worker, one after the other. With a run queued, running or waiting it lists them and asks before the restart; `--no-build` skips the rebuild and tests the containers as they are.

Each case prints one line, the items that did not hold and the run's page:

```text
passed 1.00 audit-planted-security        $0.12  1m05s
         http://localhost:3000/runs/<id>
```

`golden-out/` gets `report.json` and `summary.md`. The exit code is 0 when every case passed, 1 when one failed or could not be judged, 2 when the stack is not ready, and 130 after Ctrl+C, which cancels the current run.

Other options: `--provider copilot|claude`, `--connection <id>` (when your workspace has several Copilot connections), `--source-workspace <id>`, `--out <dir>`, `--yes` (restart with active runs).

### What it does on your stack

- It makes a workspace of its own, `golden-eval-<date>-<id>`, with a copy of your Copilot connection (deleted when the evaluation ends) and of the GitHub installation. Its runs do not show in your Default workspace's runs, Inbox or cost. The workspaces stay, so each run can be opened and read.
- A case that writes stops at its first write gate. Its outcome is read, then the run is cancelled. The runner has no code that approves, so nothing is pushed and no pull request is opened.
- Real provider usage is spent (Copilot credits or Claude tokens). Each case has a `budget_usd` and a `timeout_s`.

## Reading a result

| Result | Meaning |
|---|---|
| `passed` | Every required check held and the score is at least the case's `min_score` |
| `failed` | A required check did not hold, or the score is below `min_score` |
| `error` | The run could not be judged: no provider, a clone that failed, a provider error, a timeout. It has no score, and it is never counted as 0 |

The score is the share of scored items that hold. Read a failed case's run in the console before deciding what broke: a template that got worse, a model that varied, or a case that asks for the wrong thing.

## Adding a case

Write `evals/<template id>/cases/<id>.json` (schema: `schemas/golden-case.v1.json`); the file name is the id.

| Field | What it is |
|---|---|
| `template`, `parameters`, `input` | What is run |
| `repo`, `sha` | A public GitHub repo and a full commit id |
| `sets` | `full`, or `fast` and `full` |
| `expect.ends` | `completed`, or the write gate the run must stop at |
| `expect.only_changes`, `expect.unchanged` | Globs over the changed files (required) |
| `expect.findings` | Findings that must be reported (scored) |
| `expect.no_findings` | Places known to be fine (scored). It holds only when a check of that kind ran |
| `expect.files`, `expect.docs` | Files on the writer's branch; links and cited paths that resolve (scored) |
| `expect.tests_pass` | The gate's evidence pack reports tests passed. Only for a gate that has one |
| `min_score`, `budget_usd`, `timeout_s` | The pass mark and the limits |

Write what a case expects from the repo and from what the scanners report, never from an agent's answer: a case written from an answer only says that the answer does not change. A golden repo is data, and it must not say that it is a test or where its defects are.

Then run it live three times and set `min_score` from what you see, and record it (below).

## Updating the baseline

Read the report first. Then:

```bash
uv run python scripts/golden_eval.py full --update-baseline
git diff --stat evals/
```

It writes `recordings/<case>.json` and `baseline.json` per template. A case that could not be judged replaces nothing, and running some cases keeps the other cases' entries. It warns when a case that passed in the baseline now fails: commit that only when it is meant.

A recording holds the outcome a case is judged on (status, changed paths, links and cited paths, findings without messages, test status, usage and time), never file contents or a finding's text. Check before you commit: `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` must find nothing.

A case whose `repo`, `sha`, `parameters` or `input` changed needs a new recording.

## The replay

```bash
uv run python -m agentic_worker.golden_eval replay --check
```

It needs no database, no Docker and no model. It exits 1 and prints `Golden eval regression: <case>: ...` when a case that passed in the baseline now fails or scores lower, or when a case has no recording, a stale one, or is not in its template's baseline. A new case therefore needs its recording in the same pull request.

## Every night

The **Golden cases (live)** workflow runs the full set every night, and on demand (Actions → Run workflow, with a set and a case glob). It starts the compose stack with the fake GitHub App and real agents, uploads `golden-out/` as the `golden-eval` artifact, writes the table in the job summary and commits nothing.

It needs the repository secret `AGENTIC_EVAL_COPILOT_TOKEN`, a Copilot token that spends its owner's credits unattended. Without it the job ends green with the notice "skipped: no provider secret".

**Choose that token with care.** Anyone who can push a branch can run a workflow that reads the secret. Do not use the token of your connection on the stack without looking at its scopes: a GitHub OAuth token with `repo` reads and writes every repository you can reach. Use an account that can reach nothing else.

**A red night** means a case failed or could not be judged. Download the report, look at which items did not hold, and run that case on your stack to read it. Models vary: run it again before changing a template, and change the baseline only when the new behaviour is what you want.

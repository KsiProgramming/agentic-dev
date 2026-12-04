# Running the Architect evaluation

The Flow Architect is measured on a fixed set of goals, so a change to its instructions, its tools, the validator or the catalog can be told apart from noise. The set lives in [`evals/architect/`](../../evals/architect/): 13 cases (`cases/`), the recorded profile of each repo at a fixed commit (`profiles/`), the recorded drafts of the last live run (`recordings/`) and the report of that run (`baseline.json`). The contract is in [`specs/tech-stack.md`](../../specs/tech-stack.md) → "Architect evaluation".

Two kinds of run, and a report always says which one it is:

| Kind | What runs | Costs | When |
|---|---|---|---|
| `replay` | The recorded `propose_ops` batches, fed to today's applier, validator, catalog and templates. No model. | Nothing | Every PR and push (the `python` job of CI) |
| `live` | The real Architect on a real provider, case after case | Provider usage (Copilot credits or Claude tokens) | By hand |

A replay is deterministic, so any drop from the baseline is real. A live run measures the model, so its numbers move and are read by a person.

## Replay (no model)

```bash
uv run python -m agentic_worker.architect_eval replay --check --testcontainers
```

It seeds a throwaway Postgres (Docker is needed) with the recorded profiles and replays every case that has a recording. `--check` exits 1 and prints `Architect eval regression: <case>: ...` when a case that passed in `baseline.json` now fails, or when the first-time-valid count falls. Without `--testcontainers` it uses `DATABASE_URL`. A failing gate means today's code refuses a draft that used to be valid: fix the code, or, if the change is meant, record a new baseline (below).

## Live (a real provider)

It needs `AGENTIC_RUNTIME=claude`, a master key (`MASTER_KEY_FILE`) and a credential:

```bash
# Copilot, on a token of your own (the owner's own use of their subscription):
export AGENTIC_EVAL_COPILOT_TOKEN=...
uv run python -m agentic_worker.architect_eval live --provider copilot --out eval-out/

# Or copy a personal connection of the dev stack:
uv run python -m agentic_worker.architect_eval live --provider copilot \
    --connection <connection id> --source-workspace <workspace id> --out eval-out/

# Or Claude, with ANTHROPIC_API_KEY set:
uv run python -m agentic_worker.architect_eval live --provider claude --out eval-out/
```

`--cases "docs-*"` runs the cases whose id matches the glob. The run makes a workspace of its own (`architect-eval-<date>-<id>`, no workspace templates) and stores no draft, so nothing shows in a real workspace's Architect pages. `eval-out/` gets `report.json` and `recordings/<case>.json`; it is outside the repo by default.

### From GitHub Actions

Run the **Architect evaluation (live)** workflow by hand (Actions → Run workflow), with the provider and a case glob. It needs the repository secret `AGENTIC_EVAL_COPILOT_TOKEN` (Copilot) or `ANTHROPIC_API_KEY` (Claude); with none it ends green with the notice "skipped: no provider secret". It uploads `eval-out/` as the `architect-eval` artifact and commits nothing.

### Updating the baseline

Read the report first, and read a few drafts step by step in the console. Then record it into the set:

```bash
uv run python -m agentic_worker.architect_eval live --provider copilot --update-baseline --out eval-out/
git diff --stat evals/architect/
```

That writes `baseline.json` and `recordings/` next to the cases. A recording holds the arguments of each `propose_ops` round, the status, usage, seconds, provider, model, date and commit, and never a tool answer or the final text (they hold repo content). Check before you commit: `grep -rE "gho_|ghu_|github_pat_|sk-ant" evals/` must find nothing.

## Metrics of a workspace

```bash
uv run python -m agentic_worker.architect_eval report --workspace <id> [--days 30] [--out report.json]
uv run python -m agentic_worker.architect_eval calibrate --workspace <id> [--out calibration.json]
```

`report` prints, from the workspace's stored drafts and the runs of the workflows they made: first-time-valid, rounds, status shares, the share of proposed chat changes accepted, the edit distance before Run (the ops people made, and the ratio to the draft's accepted ops, for the first run of each draft), the run success rate and the cost against the template's. Each figure has its `n`; one with no data is `n/a`, never 0. `calibrate` prints, for each placeholder constant of 9.6, 9.8 and 9.9, its sample and whether it reached the floor for changing it.

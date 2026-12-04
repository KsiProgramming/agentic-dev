# Findings: Evaluation set and metrics in CI

Status on 2026-12-04, at the end of the build session. **The real-provider part of this phase is not done.** The set, the metrics, the runner, the replay gate and the calibration tooling are built and tested; no live run on Copilot has been made, so there is no committed baseline, no recordings, no drafts read in the console, and no calibration on real data. The merge criteria in `validation.md` that depend on those stay open.

## What was built and checked

| Piece | Where | Checked by |
|---|---|---|
| Metrics, case checks, report, recording and calibration models (pure) | `packages/engine/src/agentic_engine/architect_eval/` | `test_architect_eval_metrics.py` over `schemas/fixtures/architect-eval-metrics.json` and `promotion-cases.json` |
| Stored metrics and calibration data | `packages/store/src/agentic_store/architect_metrics.py` | `test_architect_metrics.py` (Testcontainers; a second workspace's rows are never read) |
| 13 cases, 2 recorded profiles | `evals/architect/` | `test_architect_eval_set.py` (schemas, unique ids, stored bases validate, pending ops apply, coverage, no secrets) |
| Runner: `live`, `replay`, `report`, `calibrate` | `packages/worker/src/agentic_worker/architect_eval/` | `test_architect_eval.py` (replay of a round-1 and a round-2 recording, a recording today's code refuses, `--check` exit codes, the live path on the Copilot fake) |
| CI gate and dispatch job | `.github/workflows/ci.yml`, `architect-eval.yml` | `replay --check --testcontainers` run locally (exit 0 with no baseline) |

The live-path test asserts what the Architect receives (lessons rule 1): the six draft tools, the goal and base between their tags, the repo in its context, and a `get_repo_profile` answer that is the seeded profile. It also asserts that a refused `propose_ops` call (an empty batch) is not recorded as a round and that a recording holds no tool answer and no final text.

## Not done, and what it needs

| Item from the plan | State | What is needed |
|---|---|---|
| `live` on Copilot for the full set | Not run | A Copilot credential: `AGENTIC_EVAL_COPILOT_TOKEN`, or `--connection <id> --source-workspace <id>` from the dev stack. This session had neither, and reading the dev stack's database was not authorised. |
| `baseline.json` and `recordings/` | Not committed | `live --provider copilot --update-baseline`, after reading the report. `replay --check` has nothing to compare with until then and exits 0 with a notice. |
| Three drafts read step by step (a template case, a no-template case, the injection case) | Not done | Lessons rule 1: read them in the console after the live run. |
| Three drafts accepted, run and rated on GildedRoseKata, one edited before its run; `report` on the Default workspace | Not done | Stored data: `report --workspace <default>` prints edit distance, success rate and cost against the template once those runs exist. |
| `calibrate` on the Default and eval workspaces; changing the 9.6, 9.8 and 9.9 constants | Not done. **No constant changed.** | `calibrate --workspace <id>` for each. A constant moves only when its sample reaches its floor (tech-stack, "Architect evaluation"). Most likely only the estimate spreads reach a floor on this data (open question in `requirements.md`). |
| Dispatch job with the secret set | Not run | A repository secret `AGENTIC_EVAL_COPILOT_TOKEN` (the token owner's own use, as 8.1's "self-hosted: conditional go" allows), added by the user. With no secret it is written to end green with the notice; that path was not run on GitHub either. |
| Second repo confirmed | A default was chosen | `pypa/sampleproject` (Python, GitHub Actions CI files). The plan leaves the choice to the user. Changing it means re-recording `profiles/sampleproject.json` and the cases that name it. |

## Choices made while building

- **Profiles have no summary.** The two profiles were recorded by running the profiler's own script (`PROFILE_SCRIPT`) in the sandbox image on a clone, so the facts are exactly what the platform computes, at GildedRoseKata `e49bc49` and sampleproject `621e497`. The summary is `null`: it needs a model call, and `get_repo_profile` answers the facts with `summary: null`, which the Architect already handles for a profile whose summary failed (9.1). A summary written by Copilot can be added to each file later; it is kept as written.
- **The eval workspace is named `architect-eval-<date>-<id>`**, not `architect-eval-<date>`: a second run the same day would otherwise collide on the stored bases.
- **A round is a `propose_ops` call that did not error.** The recorder pairs each call with its result; a refused call (empty batch, spent draft, unknown template) is not a round, so it is not replayed. A test checks it against the draft's own round count.
- **`first-time-valid` leaves out `failed` and `answered` drafts.** A provider failure never produced a draft, and a chat answer proposes nothing to be valid; counting either would make the rate depend on the provider's uptime or on how many questions people ask.
- **Estimate against actual uses the first completed run of the draft's workflow,** and drops a lower-bound cost (an unpriced node) from the cost fit only.

## Cases whose expectations are guesses

The expectations say what should be true, not what the Architect does today; the first live run will show which ones it misses, and each miss is a finding, not a reason to loosen the case. In particular the three `no-template` cases expect `template: null`, and the six template cases expect the template with the matching intent. If the model picks another template for a case on purpose, decide whether the case or the retrieval is wrong before editing it.

## Follow-ups for the Architect's instructions (not done here)

None yet: they come from the first live run, and changing the instructions needs its own phase and a real run (lessons rule 1).

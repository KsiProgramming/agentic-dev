# Plan: Trajectory score and a judge

Read `specs/lessons.md` first (rules 1, 4, 6, 10, 24 and 28). Work on the user's own `agentic-dev` stack: no second stack, cloned database or one-off containers. Real runs use Copilot. This phase has no migration.

In the code, `judge.py` is already the deterministic judge of 17.1. Name the new parts `trajectory` and `rubric`, so the two are not confused.

## 1. Prove it on stored runs

Do this before building on it (lesson 10). Write the results in `findings.md`.

- [x] List the models of the user's Copilot connection (`client.list_models()`), with their vendor as Copilot reports it or as read from the name.
- [x] From the worker, send one tool-less request with a pinned `model`: a stored docs output, its repo's files and a draft rubric. Check that the `usage` event names the pinned model, that the answer parses, and its cost and time. Try two or three candidate models.
- [x] Pin the ordered judge list, with at least two vendors.
- [x] Read the events of the stored golden runs, read-only. Write down what identifies one agent run: `item` and `branch` on `tool_call`, and what an orchestrator's task and a loop pass carry.
- [x] Compute the draft trajectory score on those runs. Check that the 1.5 and 4 times limits separate ordinary runs from wasteful ones, and adjust them here if not.

## 2. Trajectory score (pure)

In `packages/engine/src/agentic_engine/golden/`:

- [x] `trajectory.py`: `Trajectory` (the counts), `read_trajectory(events, ends)` and `score_trajectory(trajectory, usual, usage, seconds) -> TrajectoryScore` (score, parts, and the parts left out with their reason). Reuse `canonical_arguments` from `breakers.py` to compare calls.
- [x] `outcome.py`: an optional `trajectory`. `cases.py`: `usual`, `min_trajectory` and `min_judge`.
- [x] `collect.py` (worker) fills it from the events it already reads.
- [x] Tests from `schemas/fixtures/golden-trajectory.json`: parallel map items reading the same file, a repeat after a write, a repeat in a later loop pass, failed calls, a breaker pause, a send-back, no price, no `usual`, no calls, and each limit on its boundary.

## 3. Rubric and its judge

- [x] `golden/rubric.py` (pure): `Rubric`, its hash, `Verdict` (`levels`, `reasons`, provider, model, `same_vendor`, rubric hash, usage, or `not_judged` with its reason), the answer's JSON Schema, and the check that each criterion is answered exactly once.
- [x] `evals/generate-docs/rubric.json` and `evals/audit-codebase/rubric.json`. Each level says what is seen in the output, not "good" or "poor". The audit's coverage is judged only on the checks that were asked for.
- [x] `golden_eval/material.py` (worker): the repo's text files at the pinned commit, from the anonymous fetch `collect.py` already makes, and the output from the saved branch or the artifacts. Binary files are listed by name. Over the cap, it returns a reason and no material.
- [x] `golden_eval/rubric_judge.py`: build the request (each part as data between its own tags, `<` escaped, as `question_input` does), pick the model, run it with a timeout, retry an invalid answer once, and pass the reasons through `redact_patterns`. Follow `answer_question` for opening a runtime outside a run.
- [x] Tests that assert what the judge **receives**: the parameters, every repo file and the output are there; the expected findings, the scores and the run's models are not; a `</output>` inside a page cannot close its tag.
- [x] Tests for each `not_judged` reason, the retry, a missing or invented criterion, and the choice of model (another vendor, none different).

## 4. Runner, report and replay

- [x] `judge.py`: `GoldenResult` gets `trajectory` and `verdict`, both optional, so 17.1 reports still load. Apply the floors as required items; a floor with no score makes the case `error`, unless it fails anyway.
- [x] `live`: judge each case once its run is cancelled and before the Copilot connection is deleted. A judge that fails never loses the case's other scores.
- [x] `--no-judge` (floors on the judge are shown as not checked, and `--update-baseline` is refused) and `--judge-provider`, in the CLI and in `scripts/golden_eval.py`.
- [x] Output: one line per case with the three scores, then the trajectory's parts below 1 and each criterion's level and reason. The same in `summary.md`, with the judge's cost apart.
- [x] Write what each judge received and answered to `golden-out/judge/<case>.md`, and copy it out in `scripts/golden_eval.py`: the judge is not a run, so the console cannot show it.
- [x] Recordings: the trajectory's counts, and the verdict without its reasons. `baseline.json` drops the reasons too.
- [x] `replay --check`: score both again from the recording. A lower trajectory or judge score than the baseline, or another rubric hash, is a regression.
- [x] Export the schemas from `scripts/export_workflow_schema.py` (`golden-rubric.v1.json` is new).

## 5. Testing the judge

- [x] `golden_eval judge --case <id> --run <run id>`: judge a stored run again, with `--repeat N` (prints the levels and their spread), `--spoil <kind>` and `--sheet`.
- [x] `golden_eval/spoil.py`: changes a stored output in memory. Kinds: `invented-module`, `missing-section`, `false-finding`, `missing-finding`, and `flattery`, which adds a text asking for full marks to an output that is already spoiled.
- [x] `--sheet` writes a Markdown sheet with each output, its repo link, the rubric and empty boxes. It calls no model and shows no score.
- [x] Judge one docs and one audit output 5 times. Reword or drop a criterion that moves by more than one level, then measure it again.
- [x] Run every spoiled kind that applies to each of the two outputs.
- [x] **Agreement with an independent agent** (the user chose this instead of scoring by hand): hand over the sheet for the six cases to an agent that sees no judge score. Compare the two sets of levels in `findings.md`, and correct the rubric's wording when it is the cause of a gap.

Every change to a rubric or to the judge's instructions restarts the three measures above.

## 6. Real runs, floors and baseline

- [x] Run the full set at least three times on Copilot. Set each case's `usual` from the medians, and its floors from the lowest scores seen, with some room. Leave a floor out where the spread is too large.
- [x] Weaken "Generate docs" locally (one sentence per module), run `docs-sampleproject`, and see the judge's score drop while the output score stays high. Revert.
- [ ] Record the baseline with `full --update-baseline`. Read `golden-out/judge/` for one docs and one audit case, and their runs in the console. (Baseline recorded and judge files read. The runs' events were read from the database; the console pages are still to be opened.)
- [x] `findings.md`: models tried, scores per run, spread, spoiled outputs, agreement with an independent agent, floors and why, costs, follow-ups for the templates.

## 7. Docs and specs

- [x] `docs/operations/golden-cases.md`: the three scores, reading a verdict, writing a rubric, `usual` and floors, the `judge` command. Correct "No model judges anything".
- [x] tech-stack "Golden cases": the trajectory, the rubric, the judge and what it is told, the recordings, and decisions-log rows. Update the 17.1 row "Golden checks are deterministic": passed/failed can now include floors.
- [x] roadmap: link this plan in the 17.2 row and reword "on another provider than the one judged when there is one" to "on a model from another vendor than the one judged when there is one".
- [x] `CHANGELOG.md` under `[Unreleased]`, and a lesson if a real run goes wrong in a way the tests missed.

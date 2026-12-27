# Trajectory score and a judge

Roadmap phase: 17.2
Branch: plan/17.2-trajectory-score-judge

## Context

17.1 scores what a run produced, with deterministic checks. Two things stay invisible:

- **How the run got there.** A template can reach the same result with three times the tool calls and nobody sees it.
- **What no check can read.** For "Generate docs", the checks only see that files exist and that links and cited paths resolve. A page that is wrong, thin or useless scores 1.00.

This phase adds a **trajectory score**, computed from the run's events, and a **judge**, a model that scores the output against a rubric and says why.

- **Depends on (done):** 17.1 (cases, runner, recordings, replay), 14.4 (one agent outside a run, pattern redaction), 13.7 (what counts as the same call), 8.2 and 8.3 (Copilot, model per request).
- **Unblocks:** 17.3 (publishing gate), 17.4 (Evals page), 17.5 (model replay).
- **Principles:** 5 (repo content and agents' output are data for the judge), 6 (the judge's reasons and input can be read), 7 (small steps), 8 (a score that could not be made is empty, never 0).

**User's choices.** Optional floors per case for both new scores. The judge runs on Copilot with a pinned model from another vendor than the run's. Trust in the judge is shown in four ways: spoiled outputs, repeated judging, scores from an independent agent, and a worse template run live. The user first chose scores by hand, then chose on 2026-12-27 to have a separate agent, which sees no judge result, score the sheet instead. No person has scored the outputs.

**What the 30 golden runs stored on the dev stack show.**

- The same case varies: the security audit makes 15 to 25 tool calls, and the full audit had from 0 to 18 failed calls.
- Copilot's `auto` changes model between calls (`mai-code-2-flash`, `gpt-6-luna`, `gpt-6.1-terra`), so the full audit cost from $0.0035 to $0.0150.
- Counted by node, one docs run has 11 repeated calls in 50. Counted by map item, it has none: two agents read the same files.
- The three golden repos hold 8 to 40 KB, so the judge can be given the whole repo.

## Scope

### In scope

**Trajectory score** (pure, no model). `GoldenOutcome` gets a `trajectory` record: agents started, tool calls, failed calls, repeated calls, send-backs and unplanned pauses. The score is the mean of the parts that apply:

| Part | Full marks | Falls to 0 |
|---|---|---|
| Waste | No failed or repeated call | Every call failed or was a repeat |
| Steps | Tool calls up to 1.5 times the case's usual | At 4 times |
| Cost | As steps, on `cost_usd` | At 4 times |
| Time | As steps, on active seconds | At 4 times |
| Gates | No send-back and no pause other than `expect.ends` | Two or more (one gives 0.5) |

- `usual` (`tool_calls`, `cost_usd`, `seconds`) is written in the case, from the median of at least three runs.
- A repeated call is the same tool with the same arguments by the **same agent run** (node, map item, branch or task, loop pass), with no write by it in between.
- A part with nothing to measure (no price, no `usual`) is left out and named, never counted as 0.

**Judge.** One agent call per case, with no tools.

- **Rubric:** `evals/<template>/rubric.json` (`schemas/golden-rubric.v1.json`): 3 to 5 criteria, each with a question and a description of each level from 0 to 3. Docs: accuracy, coverage, usefulness. Audit: accuracy, coverage of the checks that were asked for, usable fixes, a report faithful to its findings.
- **What it reads:** what the run was asked for (template, parameters, input), the repo's files at the pinned commit, and the output (docs pages, or `findings.json` with messages and `report.md`). It is not told the expected findings, the other two scores or which model did the work.
- **What it answers:** for each criterion a reason, then a level. The score is the mean level divided by 3.
- **Not judged** is a result with its reason, never a 0: provider error, invalid answer twice, timeout, or a repo or output over the size cap. Nothing is cut silently.

**Floors.** `min_trajectory` and `min_judge` on a case, both optional. A score under its floor fails the case. A floor whose score could not be made makes the case `error`, unless the case fails anyway: it then stays `failed` and the floor is listed as not checked. Without a floor, the scores are only reported.

**Report.** Each case shows its output, trajectory and judge scores, the trajectory's parts, and the judge's level and reason per criterion, on the command line, in `report.json` and in `summary.md`. The judge's cost is shown apart from the run's.

**Commands.** `live` judges by default (`--no-judge` skips it, `--judge-provider copilot|claude`). A new `judge` command judges an already stored run again, `--repeat N` times or with `--spoil <kind>`, so the judge can be tested without paying for new runs.

**Replay and CI.** Recordings keep the trajectory's counts and the judge's levels, and replay scores them again. The nightly gets the new scores with no new secret.

### Out of scope

- Blocking a publish on these scores (17.3); an Evals page or API (17.4); comparing two models' runs (17.5).
- Judging ordinary runs, or showing a score in the console.
- A panel of judges, or averaging several judge calls in `live`.
- Rubrics for other templates (Milestone 16) or for a team's workflows (17.3).
- Fixing a template because of what the scores show. Findings are listed as follow-ups.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Effect on passed/failed | Optional floors per case | User's choice. The deterministic checks stay the main rule; a floor is set only where the measured spread allows it. |
| Judge's model | A short ordered list of pinned Copilot models. The first whose vendor did not serve the run is used. If none differs, it judges anyway and the report says so | User's choice, and their rule that real runs use Copilot. `auto` would change judge between nights. This rewords the roadmap's "on another provider". |
| What the judge reads | The whole repo at the pinned commit, inline, under a size cap | An agent that must judge code can read it (lesson 4). The golden repos are small, and with no tools two judgements see the same thing. |
| Independence | The judge does not see expectations or the other scores | It would otherwise repeat them. |
| Levels 0 to 3 with descriptions | Not a mark out of 10 | Few, described levels vary less and can be compared with a person's. |
| Reasons in reports only | `golden-out/` has them; recordings and `baseline.json` keep levels only | 17.1's rule: no repo content in this repo, and a reason may quote the code. |
| Trajectory limits | From each case's own `usual`, with room up to 1.5 times | A fixed budget would not fit both a scanner case and a two-module docs case. |
| Tokens | Not scored | Copilot reports 3 input tokens per call for some models. |
| Rubric changes | The recording carries the rubric's hash; a changed rubric makes it stale | Levels given under another rubric mean nothing. Same rule as a changed case in 17.1. |

## Open questions

- **Which models the Copilot account offers.** Not known yet. Group 1 of the plan lists them and pins the judges. As `auto` picks Microsoft and OpenAI models, the first judge will be a Google or Anthropic model **on Copilot** (not the Claude provider).
- **Which cases get floors, and their values.** Set in the build from the measured spread. A case with too much spread gets none, and `findings.md` says why.
- **Agreement with an independent agent.** The build stops once and gives a scoring sheet: six outputs, three or four criteria each. A separate agent fills it in without seeing the judge's scores (the user's choice). It needs doing before the merge.

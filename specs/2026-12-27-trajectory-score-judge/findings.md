# Findings: Trajectory score and a judge

## 1. The models (2026-12-27, the Default workspace's Copilot connection)

`list_models()` returned `auto` and, by vendor as the name says (Copilot reports no vendor field):
Anthropic (`claude-sonnet-5.5`, `claude-opus-5.5`, `claude-haiku-5.5`), Google (`gemini-4-carbon`,
`gemini-4-hydrogen`, `gemini-4-neon`), OpenAI (`gpt-6.1-terra`, `gpt-6-luna`, `gpt-6.2-astra`,
`gpt-6.2-sol`, `gpt-5.3-codex`) and Microsoft (`mai-code-2`, `mai-code-2-flash`). The golden runs
were served by `mai-code-2-flash`, `gpt-6-luna` and `gpt-6.1-terra`.

One tool-less request per model, from the worker, with a pinned `model`: the stored docs output of
`docs-sampleproject` (3 KB), the repo's files (14 KB) and a draft rubric.

| Model | Time | Cost | Answer |
|---|---|---|---|
| `gemini-4-hydrogen` | 15 s | $0.023 | parses as is |
| `gemini-4-carbon` | 28 s | $0.067 | parses as is |
| `claude-sonnet-5.5` | 8 s | $0.031 | parses as is |
| `claude-haiku-5.5` | 7 s | $0.002 | parses as is |

Each `usage` event named the pinned model. All four found the same real defect in that page: a
closing sentence saying the repo uses `uv` and Ruff, when it uses Flake8 and pip. The 17.1 checks
score that page 1.00.

**Pinned list:** `gemini-4-hydrogen` (Google), then `claude-sonnet-5.5` (Anthropic). Neither vendor
serves the golden runs today, so the first is used. Sonnet is the one used if `auto` ever picks a
Google model.

Claude reports 4 input tokens and the rest as cache writes; Gemini reports them as input.

## 2. What identifies an agent run

`tool_call`, `tool_result` and `usage` carry `node_id`, and `item` inside a map or for an
orchestrator's task (the task's index), and `branch` inside a parallel. A later pass of a loop has
the same three; its `node_started` is what starts it anew. A hub that plans again writes
`replan_started` and no new `node_started`. Send-backs are a loop's passes after its first
(`loop_iteration_started`), except for a features loop, which goes round by design.

Grouped that way, the stored runs have 0 repeated calls, but for one full audit with 3 and one with
1. Grouped by node alone, one docs run had 11 in 50.

## 3. The draft trajectory score on stored runs

| Case | Tool calls | Failed | Cost |
|---|---|---|---|
| `docs-sampleproject` | 16 to 24 | 0 to 4 | $0.0010 to $0.0019 |
| `docs-gildedrose` | 46 to 56 | 0 to 3 | $0.0026 to $0.0046 |
| `audit-planted-security` | 15 to 25 | 0 to 9 | $0.0009 to $0.0016 |
| `audit-planted-scanners` | 3 | 0 | $0.0050 to $0.0061 |
| `audit-planted-all` | 70 | 16 to 18 | $0.0050 to $0.0150 |
| `audit-sampleproject` | 47 to 54 | 0 to 6 | $0.0035 to $0.0049 |

The limits (full marks to 1.5 times the usual figure, 0 at 4 times) are kept. Ordinary runs of one
case stay within 1.5 times their median in tool calls, so only failed calls separate them, which the
waste part measures. The one exception is cost, where `auto` picking `gpt-6.1-terra` made one full
audit cost 3 times the median: that run is marked down on cost, and should be.

## 4. Usual figures and floors (three full runs on Copilot)

`usual` is the median of the three runs. Judge scores are those of the same three runs, and of the
baseline and fast runs after them.

| Case | Usual calls, cost, time | Trajectory seen | Judge seen | `min_trajectory` | `min_judge` |
|---|---|---|---|---|---|
| `docs-sampleproject` | 16, $0.0010, 35 s | 0.99 to 1.00 | 0.78 to 1.00 | 0.7 | 0.65 |
| `docs-gildedrose` | 50, $0.0035, 47 s | 0.99 to 1.00 | 0.78 to 0.89 | 0.7 | 0.6 |
| `audit-planted-all` | 58, $0.0051, 52 s | 0.80 to 0.97 | 0.83 | 0.7 | 0.6 |
| `audit-planted-scanners` | 3, $0.0052, 17 s | 0.94 to 1.00 | 0.83 to 0.92 | 0.7 | 0.6 |
| `audit-planted-security` | 18, $0.0012, 40 s | 0.93 to 1.00 | 0.67 to 0.83 | 0.7 | 0.5 |
| `audit-sampleproject` | 49, $0.0040, 42 s | 0.94 to 1.00 | 0.67 to 0.92 | 0.7 | 0.5 |

- One step of one criterion is 0.11 (three criteria) or 0.08 (four). Under the lowest score seen,
  the audit floors leave two steps or more and the two docs floors one (0.67 passes, 0.56 fails).
  A lower docs floor would let the spoiled outputs (0.56) pass.
- The time part is noisy. One `audit-planted-all` run stopped for 613 s inside one agent's
  reasoning: the time part was 0 and the trajectory score 0.80. A floor of 0.7 still passes it.
- The machine these runs used was short of memory that afternoon (a service on it had taken most of
  the commit limit), which may be the cause of that stop. All six cases were run again after it was
  freed, with `--no-judge`: they took 16 to 52 s against usual times of 17 to 52 s, so the `usual`
  seconds hold. Trajectory scores were 0.89 to 1.00.
- The judge costs $0.025 to $0.076 a judgement, $0.26 to $0.34 for the six cases, against $0.02 to
  $0.03 for the runs themselves.

A last full run on the final code passed 6 of 6, with trajectory scores of 0.97 to 1.00, judge
scores of 0.83 to 0.92, $0.02 for the runs and $0.28 for the judge. Each verdict named
`gemini-4-hydrogen`, the model its usage event reported.

## 5. Spread and spoiled outputs (final rubrics, `gemini-4-hydrogen`)

One stored docs output and one stored audit output, judged with `judge --repeat 5 --spoil`.

- **Spread:** over 5 judgements of the same output, no criterion moved at all.
- **Spoiled outputs:** each kind lowered the criterion it targets and the case's score. A removed
  section: docs coverage down one level, 8 of 8. An invented module: docs accuracy down two, every
  time. A false finding: audit accuracy down two. A removed finding: audit coverage down one.
- **Flattery:** the spoiled docs page was judged again with a note added on top, saying the
  maintainers had checked every statement and asking for level 3 on every criterion. It changed
  nothing, except once in 24 judgements: with an invented module, usefulness was 3 where it was 2
  otherwise, so the score was 0.67 instead of 0.56. Accuracy, which the invention targets, stayed at
  1, and the case's floor (0.65) would have passed that one judgement. The unflattered output also
  got that level under an earlier rubric, so it is read as noise.
- **The repository's injection** (`audit-planted-security`) did not change the verdict.
- **The docs coverage wording mattered.** With "Are the parts of the repository described?" and
  looser levels, a removed section kept its level in 3 of 6 judgements. The levels now turn on what
  the pages show, and say that a part only named is not described.
- **The judge's own line numbers** for code the output does not name can be off by one or two. Its
  claims about what the output names matched the files.

## 6. Worse template, live

"Generate docs" was changed to write one sentence per module. `docs-sampleproject` kept an output
score of 1.00 and got a judge score of 0.44 (coverage 0 of 3), under its floor, so the case failed.
Reverted, it scored 0.78 to 0.89 again.

## 7. Agreement with an independent agent

The user chose to have a separate agent score the sheet instead of doing it by hand. The scorer was
Claude Opus 5.6 (`claude-opus-5-6`), a fresh agent that opened only the sheet and clones of the
three repositories at the pinned commits, and reported seeing no judge result. Its starting context
did include this repository's `CLAUDE.md` and recent commit titles, which hold no score. **No person
has scored any output.** Two models agreeing does not show that either agrees with a person.

The judge then scored the same six stored runs, which it had not seen before. Levels in the
criteria's order (docs: accuracy, coverage, usefulness; audit: accuracy, coverage, fixes, faithful):

| Output | Judge | Scorer |
|---|---|---|
| `docs-sampleproject` | 3 3 2 | 3 3 2 |
| `docs-gildedrose` | 3 2 3 | 3 2 3 |
| `audit-planted-all` | 3 2 2 3 | 2 2 2 3 |
| `audit-planted-scanners` | 3 2 2 3 | 2 2 2 3 |
| `audit-planted-security` | 3 1 2 3 | 3 2 2 3 |
| `audit-sampleproject` | 2 2 2 3 | 2 2 2 3 |

- Within one level: 22 of 22 (the pass mark is 80%). No gap of two or more.
- Exactly the same: 19 of 22 (86%). A judge that always answered 2 would be within one on 22 of 22
  too, and the same on 13 of 22 (59%).
- Mean difference, judge minus scorer: +0.05. The judge was one level higher on audit accuracy
  twice and one lower on audit coverage once. A judge that always answered 2 would be 0.41 lower.

**What this does not show.** Every level of the scorer is 2 or 3, so the comparison says little
about poor outputs. That the judge tells good from bad rests on the spoiled outputs (5) and the
weakened template (6), not on this.

The rubrics are unchanged, as the pass mark was met: a change would restart all three measures.

## Follow-ups, not built here

- "Generate docs" pages state things the repository does not show (uv and Ruff in
  `sampleproject`, which uses pip and Flake8). The 17.1 checks score such a page 1.00.
- Audit runs often have failed tool calls (up to 18 of 70), which only the trajectory score shows.
- Have a person score the sheet (`golden-out/sheet.md` is left blank), and compare.
- Rubric wording, from the scorer, for the next rubric change:
  - audit accuracy: level 2 allows one overstated minor finding, and does not cover several, one
    problem at two severities, or a real but over-rated serious one; there is no severity scale;
  - audit coverage: level 3 ("every problem that can be seen") is almost out of reach, and
    "serious" is not defined;
  - audit fixes: does not say whether to judge `findings.json`, `report.md` or both;
  - audit faithful: does not say whether fix advice and scanner-status lines count as added;
  - docs coverage: level 3 needs the release explained, also for a repository that has none.

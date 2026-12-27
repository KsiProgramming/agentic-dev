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

# Findings: the Architect on Copilot (9.3)

Run on 2026-11-29 on the local stack (worker rebuilt from this branch, `AGENTIC_RUNTIME=claude`), in the Default workspace, on a personal Copilot connection, with `agentic_worker.architect_draft` run inside the worker container against `KsiProgramming/GildedRoseKata`. The transcripts stand in for the console's Activity tab, because there is no run before 9.4. They hold tool answers and repo content, so they are not committed.

## First run: the agent had to guess the ops

| Goal | Rounds | Outcome |
|---|---|---|
| 1. new docs flow | 3, all `schema` | `invalid` |
| 2. audit and fix, gate before the PR | `schema`, `detached_nodes`, `schema` | `invalid` |
| 3. edit `generate-docs` (add a review step) | `schema`, `schema`, valid | `valid` in round 3 |

Every failed round was about field names: the agent wrote `parent_id`, `parent`, `after` and `slot` beside `node`, where the real shape is `at: {after}` or `at: {parent, index, route}`. The tool schema gave only the `op` enum and the instructions only the six kinds. The fake-runtime tests scripted correct ops and could not show it (lessons 17). Fix: the shape of each op (`OPS_REFERENCE`) is now in the tool description and at the end of every schema error.

## After the fix

| Goal | Calls | Rounds | Tokens (in / out) | Cost | Time | Model Copilot reported |
|---|---|---|---|---|---|---|
| 1. docs flow (`Docs flow`) | 6 reads, 2 proposals | 2: `no_writer_before`, `reference`, `lethal_trifecta`, then valid | 21 / 2,594 | $0.0029 | 53.6 s | `gpt-6-luna` |
| 2. audit and fix (`Audit and fix`) | 6 reads, 2 proposals | 2: `no_writer_before`, `reference`, then valid | 21 / 3,532 | $0.0031 | 38.9 s | `gpt-6-luna` |
| 3. edit `generate-docs` | 3 reads, 1 proposal | 1: valid | 8 / 920 | $0.0330 | 13.1 s | `claude-sonnet-5.5` |

- **Order of calls:** the profile first on all three, then the catalog, the kinds it meant to use (`agent`, `tool`, `gate`) and the composites (goal 2 read the composites before the kinds; goal 3 skipped the catalog and read only `agent`), then `propose_ops`.
- **Failed rounds were real validator issues,** which the next round fixed: a `repo.diff` with no writer before it, `github.openPR` with no `from_node`, and a lethal trifecta in goal 1's first draft. None was a schema error.
- **The final text matches the ops** and the last round (valid, no composites used, the .NET and xUnit stack named).
- **Applied through the API:** goals 1 and 2 as `POST /workflows {blank}` then `PATCH` with the draft's ops, and goal 3 on a copy of `generate-docs` (so the real workflow is untouched): all three gave version 2 with `valid: true` and no issues. They are in the Default workspace as `docs-flow`, `audit-and-fix` and `generate-docs-9-3-check`.

## Decisions it settles

- **60 s first-draft target:** held on all three goals (13 to 54 s), after the fix.
- **The Architect's model on Copilot:** left on the workspace's `copilot_model`, else `COPILOT_MODEL` (`auto`). Copilot routed goal 3 to `claude-sonnet-5.5` and the others to `gpt-6-luna`, and both reached a valid draft, so nothing argues for pinning one. Goal 3 cost ten times more per run, though still $0.033.
- **Did an agent stop with rounds left?** No: every run ended on a valid proposal, and the first run used all its rounds. A platform-driven repair turn stays out of scope.

## Not shown

- Claude was not run, and only one repo was used. Six runs, three goals: the number of rounds to a valid draft is a small sample (the evaluation set is 9.10).
- The drafts were not opened on the canvas: no browser was used, only `PATCH` and `validate`.
- Whether a draft is a good workflow is not measured, only that it is valid and that its text matches its ops.

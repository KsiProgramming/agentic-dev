# Findings: Architect chat on real runs (9.5)

Status: **Copilot done, Claude not run.** Everything below ran on real GitHub Copilot (`gpt-6-luna`) on the local stack, on `KsiProgramming/GildedRoseKata`, from 2026-11-30. By request the runs used Copilot only, so the plan's Claude journey is still open. Turns were read from the stored drafts (rounds, issues, ops, text) and in the browser; the console's Activity page was not read step by step.

## What ran

- **API journeys** (`scratchpad` drivers, not kept): a goal draft, Create workflow, a question, a change that needs a gate and a writer, Reject, a follow-up that excludes the refused part, a follow-up that asks for it again, Accept and Save with `architect_turns`.
- **Browser journeys** against the real Copilot worker: Accept all, Save, a message from the composer (Drafting, the activity line, the preview), Reject, a proposal with several changes (untick, Accept selected, Save), Stop.
- **Playwright on the fake stack:** the four new chat journeys, the four 9.4 specs, the layout specs and the a11y specs at 375, 768 and 1440 px in light and dark.

## Copilot, per turn

| Turn | Message | Result | Time | Rounds | Tokens in / out | Cost |
|---|---|---|---|---|---|---|
| goal | Document the public API of this repo and keep a changelog | valid | 26 s | 2 (`no_writer_before`, then valid) | 12 / 2,364 | $0.0018 |
| question | why does it have these steps? | answered, no ops | 9 s | 0 | 3 / 241 | $0.0004 |
| change | add a human approval gate, then a step that opens a pull request | valid | 21 s | 2 (`reference`, then valid) | 15 / 1,034 | $0.0018 |
| follow-up | add only the gate, not the pull request step | valid, gate only | 24 s | 1 | 15 / 450 | $0.0014 |
| follow-up | now add the pull request step too, after the gate | valid | 19 s | 2 | 12 / 615 | $0.0012 |
| change | we need to publish this to a pull request (no gate mentioned, new workflow) | valid: `repo.commit`, gate, `github.openPR` | 27 s | 2 | 18 / 1,772 | $0.0024 |
| change | rename the gate and make a rejection cancel the run | valid, one `Changed` card | 21 s | 1 | n/a | $0.0013 |
| change | add a security review agent and a test-writing agent | valid; added only the missing one, saying the other existed | 34 s | 1 | n/a | $0.0016 |

- **Turn time is 9 to 38 s**, inside the mission's 60 s target for a first draft. A turn costs $0.0004 to $0.0027.
- **A question is answered as text, without `propose_ops`.** It held on every question asked (three). The Architect does not propose ops for a question on Copilot.
- **The repair loop works on the platform's own rules.** Publishing needs a writer (`no_writer_before`, `reference`) and a gate (`publish_without_gate`); the Architect found them within 3 rounds and, after the fix below, added the gate on its own.
- **The follow-up respected a refusal, and re-proposed when asked.** After a rejected valid proposal, "add only the gate" proposed only the gate, and "now add the pull request step too" proposed it again.
- **Accept, Save and the audit entry:** a saved version holds `architect_turns` in its `workflow.updated` entry. A turn stopped with Stop ends `Cancelled` with "The turn was stopped."
- **What the Architect was told** matched the pinned request, except for the decision wording, which was a gap (below).
- **History caps:** not measured. Turns were short and a thread held at most 10, so neither the 10-turn nor the 16,000-character limit was reached.

## Gaps the tests missed, and their fixes

1. **A closed invalid proposal read as a refusal** (lessons 18). First real run: "publish to a PR" ended invalid; the person closed it; "yes add both the gate and the pr opener" then left out the writer change because the history said it was refused, and the agent stopped with a round left. Fixed in `conversation_text` and the chat instructions; the same request now ends valid in 2 rounds.
2. **Both web tab sets had triggers pointing at panels that do not exist** (`aria-valid-attr-value`, critical): the pane's Architect/Step tabs and, already in 9.4, the goal sheet's New/Change tabs. The a11y specs caught it, so the 9.4 goal-sheet spec had been failing. Fixed by dropping `aria-controls` on those triggers.
3. **The builder header overflowed at 768 px.** The extra "Ask the Architect" button made the action row wider than the page. It now sits in the status row, which wraps.
4. **The thread opened at its top**, so the proposal and its buttons were below the fold. It now scrolls to the latest turn. The composer was made shorter, and an all-accepted decision no longer repeats its changes.
5. **The fake Architect proposed a fixed node id**, so asking twice on one workflow ended `duplicate_node_id`. It now picks free ids.

## Still to do

- The Claude journey (`claude-opus-5-5`), and reading each turn's Activity page in the console.
- The history caps against real token counts on a long thread (10+ turns).
- `setParam` on `tools` replaces the whole list: the Architect wrote the full list each time here, but a proposal that writes only the new tool would drop the others. Not seen in these runs.
- A stale proposal (the canvas edited while a turn runs) was covered by unit tests only, not live.

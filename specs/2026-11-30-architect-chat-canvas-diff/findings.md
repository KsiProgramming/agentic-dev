# Findings: Architect chat on real runs (9.5)

Status: **partial.** One Copilot run read from the stored turns (2026-11-30, workflow `product-maturing`, repo `KsiProgramming/GildedRoseKata`, model `gpt-6-luna`). The Claude run and a step-by-step read of each turn's Activity in the console are still to do, so the plan's group 8 is not finished.

## Copilot, per turn

| Turn | Message | Result | Time | Rounds | Tokens in / out | Cost |
|---|---|---|---|---|---|---|
| 1 | why is the technical writer last? | `answered`, no ops | 38 s | 0 | 6 / 466 | $0.0008 |
| 2 | we need to publish this to pr | `invalid`, 2 ops, closed by the person | 30 s | 3 (reference, reference, publish_without_gate) | 24 / 1,849 | $0.0023 |
| 3 | yes add both the gate and the pr opener | `invalid`, 2 ops | 60 s | 2 | 15 / 3,452 | $0.0027 |

- **A question was answered without ops.** Open question 2 of the requirements: Copilot answered it as text and did not call `propose_ops`.
- **A turn takes 30 to 60 s on Copilot**, within the mission's 60 s target for a first draft. This is measured on three turns only.
- **The platform's rules shaped the repair loop, as designed.** The PR tool needs a writer (`from_node` must be one) and a gate after it (`publish_without_gate`). Turn 2 found the writer rule in rounds 1 and 2 and the gate rule only in round 3, so it ran out of rounds.
- **The follow-up did not respect the person's intent: it respected the history too much.** See lessons 18. Turn 3 left out the `write` change because turn 2 had been closed, though turn 2 was never valid. It also stopped with a round left. Fixed in this PR: `conversation_text`, the chat instructions, and a test. The fix is not yet run on a real provider.
- **What the Architect was told** matches the pinned request (conversation, message, base workflow), except for the decision wording above, which was the gap.
- **History caps:** not measured. Three short turns say nothing about the 10-turn and 16,000-character limits.

## Still to do

- Run the same journey on Claude (`claude-opus-5-5`) and on Copilot again with the lessons 18 fix: a change that needs a gate and a writer should end valid.
- Read each turn's Activity page, and record the tokens of a long thread against the caps.
- One more gap to look at: `setParam` on `tools` replaces the whole list, so the Architect writing `["repo.write_file"]` would drop the node's other tools. Check what turn 2 did to `write`'s tools.

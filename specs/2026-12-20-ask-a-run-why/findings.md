# Findings: the spike (group 2)

`run_question_cli` on Copilot (model `mai-code-2-flash`, the workspace default) on a real stored run: `plan-build-review` on the GildedRoseKata repo (an orchestrator `implement` with one task writer, `engineer`, a `reviewer` and an approval gate; 4 writes to `README.md` and `CONTRIBUTING.md`; 265 events). Transcripts were written outside the repo. Run on 2026-12-20 from a one-off container of the worker image with the working tree's packages mounted, because the stack's own worker predates the code.

## What the calls were

| Question | Calls, in order | Cited | Tokens (in / out) | Cost | Time |
|---|---|---|---|---|---|
| Why did the engineer change README.md? (1st) | `file_history`, `search_events`, `read_turn 122`, `read_diff engineer` (refused), `read_turn 85` | turns 85, 122 | 22,980 / 578 | $0.0010 | 38 s |
| Same question, after the fix below | `file_history`, `list_steps`, `read_turn 122`, `read_diff implement.contributing-docs`, `read_output implement`, `read_output engineer` | turns 85, 122 | 14,071 / 474 | $0.0006 | 35 s |
| What did the reviewer find, and why was the work sent back or approved? | `list_steps`, `search_events`, `list_turns` ×3, `read_output reviewer`, `read_turn` ×3 | turn 218 | 7,825 / 652 | $0.0005 | 39 s |

- It started with `run.file_history` for the file question and with `run.list_steps` for the run question, as the instructions say. It read the turns it cited (the one citation of a turn it had not read, 85, came from a `search_events` hit: allowed, since a tool returned it).
- **Citations:** every marker was `[turn N]` with an N a tool returned; none was dropped. Copilot followed the format without the wording being pinned beyond the instructions (open question 2 answered for this model).
- **Limits:** the most calls was 9 of 20 and the longest run 39 s of 180 s. The limits held with room; the numbers stay.
- **Cost:** under a tenth of a cent a question on this model.
- **The answer was grounded:** the second answer noticed that the diff also reworded an unrelated sentence and removed a trailing newline, from `run.read_diff`, which the turn alone does not show.

## What the spike changed

1. **`run.read_diff` refused the step the agent had just been told wrote the file.** In an orchestrated run the events belong to the task's agent (`engineer`), while its branch is saved under the writer key `implement.contributing-docs`. The agent passed `engineer`, got "is not a writer of this run" and gave up on the diff. Fixed: `run.file_history` now lists `writers` (the keys of the saved branches that changed the path), `read_diff`'s `node` is described as a writer key, and its refusal lists the run's writers. The second row above shows the agent using the key. Pinned by `test_a_writers_saved_diff_and_the_keys_file_history_names` (store) and the refusal text test (tools).
2. Nothing else: the instructions and the other descriptions stayed as written.

## Left for the real run (group 6)

The same questions through the console and the job, including a follow-up that depends on the first answer.

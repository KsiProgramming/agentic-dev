# Why beside the diff

Roadmap phase: 14.2
Branch: plan/14.2-why-beside-diff

## Context

14.1 put the run, workflow and node in every platform commit. At the gate, though, an approver still sees a diff with no reason attached: to learn why a hunk was written they leave the review, find the writer's step in the console and search its Activity for the call. 14.2 puts the reason next to each hunk. It serves mission principle 6 (Transparency: "every agent action … is visible") and principle 8 ("runs are readable as a story").

**What exists.**

- Agents change files only through `repo.write_file` (`agentic_tools.repo.server`), which takes the whole new text of a file. The SDK's own file tools are off for both providers (tech-stack → Copilot adapter, "Tools are ours").
- Each call is in the append-only event log as a `tool_call` (`call_id`, `name`, `arguments` with `path`, the full `content` up to 1 MB and the optional intent `description`, 11.8), followed by its `tool_result`. Every event has a `seq` and the step's node.
- The console derives turns on the client (`agentTurns`, `WorkBlock`): a turn is a work block (reasoning, notes, tool calls) plus its answer.
- The gate's `changes` (3.6) and each saved branch version's `changes` (12.3) have `before` and `after` for editable files. Both are computed in the worker (`branch_file_changes`, `agentic_worker.review`).
- Review comments (13.6) already sit in the diff as Monaco view zones (`diff-view.tsx`, `review-zone.ts`; design language → Comments in a diff). The list above the files is the keyboard path.

**Depends on.** 3.6 (gate review), 12.2/12.3 (saved branches and the changes sheet), 12.4 (rerun from a step), 13.6 (zones in the diff), 14.1 (commit trailers). All are done.

**Unblocks.** 14.3 (edit share) counts lines by origin using the same line attribution. 14.4 (ask a run why) can cite the same turns.

## Scope

### In scope

- **Line attribution by replay (engine).** A pure function replays, in `seq` order, each successful `repo.write_file` call that reached a shown branch, starting from the file's `before`. It gives every line of `after` an origin: the call that last wrote it, plus every call that wrote that line before. Deleted lines are anchored to the line they sat under.
- **Which calls count for a branch:** the writer's own steps in every loop pass; the writers it started from (`start_from`); for an integration branch (6.3), its orchestrator's task writers; for a rerun from a step (12.4), the original run's carried steps, following `rerun_of`.
- **Lines no recorded call wrote are labelled, never guessed:**
  - "Edited at the gate": an approver's edits in an earlier pass, replayed from `approvals.edits`;
  - "From the integration merge": lines only the merge produced;
  - "No recorded write": lines the replay cannot explain.
- **`why` on each editable `changes` entry:**
  - in `gate_waiting` and `GET /runs/{id}/gate` (computed when the gate pauses);
  - in each saved branch version's `changes`, so `GET /runs/{id}/changes` carries it (computed when the version is saved).
  - Each line range names its last writer and its touching writers as refs: `run_id` when it is another run, `step`, `seq`, `call_id`, `kind` and the turn's `note`.
- **The turn's note**, captured at attribution time as plain text cut to 200 characters: the agent's last note before the call in that turn, else the call's intent (`description`), else the call's mechanical line ("Wrote `src/app.ts`").
- **`GET /runs/{id}/turns/{seq}`**: the turn that holds the tool call at `seq`, returned as that step's events from the turn's start to its answer. The `content` of a `repo.write_file` call is cut, because the diff already shows it. The call returns `404` when the seq is not an agent's tool call. The Inbox and the changes sheet have no event stream, so they use this.
- **Review sheet (dock), Inbox review and read-only changes sheet (12.3):**
  - Each hunk has a quiet marker above it on the changed side, a Monaco view zone: the step (mono), the note as text, and "N turns" when more than one turn touched the hunk.
  - A "Why" list per file is the keyboard and screen-reader path. Each hunk is a row with its line range, last writer, note and "Open turn".
  - "Open turn" shows a turn panel inside the sheet: that turn's work block (the existing `WorkBlock`, read-only) with the call highlighted, the turn's answer, and every turn that touched the hunk, newest first, each one openable. Below 1024 px the panel replaces the diff, and "Back to the diff" returns to it.
  - A carried-over hunk reads "Written in run <id8>" and opens the original run's turn.
- **Spec updates in the same PR:**
  - `tech-stack.md`: Gate review, Saved branches and Run console (review sheet), plus decisions-log rows;
  - `design-language.md`: "Why in a diff";
  - a `CHANGELOG.md` entry.

### Out of scope

- A hunk-level "why" for files without contents (binary, too large, past the limit, deleted, renamed). Their row lists the calls that wrote the path, with no line ranges.
- Recording changed ranges at write time in `repo.write_file`. The replay needs no change to the tools or to what agents receive.
- Counting the share people edited (14.3).
- Asking a run why in chat (14.4).
- Writing the record into the repo (14.5).
- Gates that paused before this phase. Their payload has no `why`, and the UI shows the diff as before.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| How hunks are attributed | Replay `repo.write_file` contents from the event log, in the worker, when the gate pauses and when a branch version is saved | The event log already holds every write in full. A pure engine function is easy to test, and it changes neither the tools nor what agents receive (lessons rules 1 and 21 are not triggered). Computing it once with the gate fixes the result, so a resume shows the same thing. |
| Shape of `why` | Line ranges on the `after` side plus deletion anchors, not hunks | Monaco computes its own hunks with a different algorithm. Line ranges let the client join with whatever hunks Monaco draws: a hunk's last writer is the newest ref among its lines, and its touching writers are the union. |
| Where `why` lives | An optional key on each `changes` entry, in `gate_waiting` and in `run_branches.changes` (JSON) | No migration. Older payloads simply have no key. |
| Lines with no recorded call | Labelled kinds (`gate_edit`, `merge`, `unrecorded`) | Principle 8: numbers and labels are truthful. A guess would point an approver at the wrong turn. |
| The turn's note | Last note before the call, else intent, else mechanical line; plain text, at most 200 characters | It matches the console's Activity rows. It is agent output, so it is shown as text (CLAUDE.md rule 11, mission principle 5). |
| Opening the turn | A panel inside the sheet, fed by `GET /runs/{id}/turns/{seq}` | "Done when" says "without leaving it". The Inbox and the changes sheet have no event stream, and a carried-over turn lives in another run. |
| Keyboard path | A per-file "Why" list. Zones are notes and never take focus | This follows design language → Comments in a diff (13.6). |

## Open questions

- None blocking. The caps (hunks per file, refs per range) are set in the plan and confirmed against the real Copilot run.

# Edit share

Roadmap phase: 14.3
Branch: plan/14.3-edit-share

## Context

An approver can edit an agent's files before approving a gate (3.6). Nobody measures how much they change, though. A workflow whose PRs are rewritten by hand at every gate looks the same as one whose PRs are approved untouched. 14.3 counts, at each approval, the lines the agent wrote, the lines a person changed and the lines kept. It shows the share edited on the run and across the workflow's history. This serves mission principle 6 (Transparency) and principle 8 ("numbers are truthful"). It also gives the success measure "user edit distance before Run" a sibling at the gate.

**What exists.**

- `POST /runs/{id}/approvals` takes `edits: [{node_id, path, content}]`. `record_approval` (`agentic_store.approvals`) checks them against the gate's last `gate_waiting` `changes`, which hold `before` and `after` for each editable file, and stores them on `approvals.edits` (tech-stack → Gate review).
- 14.2 added `why` to each editable `changes` entry, computed in the worker when the gate pauses. `why.ranges` are line ranges of `after` that differ from `before`, each with a `last` ref of kind `call` (an agent's `repo.write_file`), `gate_edit` (an earlier pass's approver edit), `merge` (the integration merge) or `unrecorded`. A file has at most 200 ranges (`MAX_RANGES`).
- The run row already keeps counters, so lists never scan the log (`runs.protected_attempts`, 13.5).
- Runs record `workflow_id` and `workflow_version` (5.7) or `template_id`. The workflow page has a History sheet (`HistorySheet`, `@/workflows/history`), and the start screen has a template gallery (`@/templates/template-gallery`).
- The run console's stat strip has five tiles (tech-stack → Run console → Figures). `Percent` is the display component for a share.

**Depends on.** 3.6 (gate edits), 5.7 (stored workflow versions), 11.9 (stat strip), 14.2 (line attribution). All are done.

**Unblocks.** 20.6 (workspace metrics: "share approved without edits from 14.3").

## Scope

### In scope

- **Counting rule (engine, pure).** For each editable file of an approved gate, line by line, with line endings normalised (`\r\n` read as `\n`); any other change, whitespace included, counts:
  - `agent`: the lines of `after` whose last writer is an agent's call. They come from `why.ranges` with `last.kind == "call"`. A file with no `why`, or with exactly `MAX_RANGES` ranges (it may be cut off), uses the plain `before`→`after` diff: every line it adds or rewrites is the agent's. The file records which source it used (`attribution: "why" | "diff"`).
  - `kept`: agent lines found unchanged in the approved text (the edit's `content`, else `after`).
  - `edited`: agent lines the person rewrote or removed (`agent - kept`).
  - `added`: lines the person wrote that rewrite no agent line. These are pure inserts, the extra lines of a longer rewrite, and rewrites of lines the agent did not write (base code, an earlier gate edit, the merge).
  - **Share edited** = `(edited + added) / (agent + added)`. It is between 0 and 1. A file with `agent + added = 0` adds nothing to the share.
- **Which approvals count.** Every approval, made by a person, of a gate whose `changes` list at least one editable file. An approval with no edits counts with a share of 0%. Each approved pass of a gate in a loop counts the diff it showed. These do not count:
  - rejects and requests for changes;
  - automatic passes (`source: "checks_passed"`);
  - selection, breaker and adaptation gates;
  - summary-only gates.
- **Files left out.** Files without contents (binary, too large, past the limit, deleted, renamed) cannot be edited and have no lines. They are not counted, and the counts give their number (`files_skipped`).
- **Storage.**
  - `approvals.edit_counts` (JSONB, nullable): the per-file counts and their totals, written by `record_approval` in the approval's transaction.
  - `runs.edit_counts` (JSONB, nullable): the run's totals summed over its counted approvals. These are `gates`, `gates_unedited`, `files`, `files_skipped`, `agent`, `kept`, `edited` and `added`, plus whether any file fell back to the diff.
  - One Alembic migration. Older approvals and runs stay `null`, never zero.
- **API.**
  - `GET /runs` and `GET /runs/{id}` carry `edit_counts` (`null` until a counted gate is approved).
  - The approval answer adds the gate's totals.
  - The `gate.approved` audit entry adds the counts. They are numbers only, never content (tech-stack → Audit log: "edited paths, not edits").
  - `GET /edit-share?workspace_id=&workflow_id=|template_id=` returns the workflow's history over its ended runs. It is grouped `by_version` (stored workflows only, newest first) and `by_week` (the last 12 weeks, in the workspace's time zone, oldest first). Each bucket has `runs`, `gates`, `gates_unedited`, the line counts and `share`. Weeks with no counted run are listed with `runs: 0` and no share.
- **Console.**
  - A sixth tile, **Edited**, appears in the run's stat strip once the run has a counted approval. It shows the `Percent`, with "N of M lines · K files" under it. Its tooltip says what is counted, and notes "Counted from the diff for some files" when a file fell back.
  - Before a counted approval the tile is absent, never an empty "—" (design language: no empty stat tiles).
  - The tile links to the workflow's history: the stored workflow's History sheet, or the template's card for a template.
- **Workflow history.**
  - The History sheet (`HistorySheet`) starts with a "Share edited" `StatStrip` (last 30 days and all time, each with its run count) and a 12-week list (week, `Percent`, runs).
  - Each version row adds "Edited 12% · 5 runs" when it has counted runs.
  - Each template card in the gallery has a quiet line, "Edited 14% over 30 days", when the template has counted runs, and nothing otherwise.
  - Each history view has its loading, empty ("No approved changes yet.") and error (Retry) states.
- **Spec updates in the same PR:**
  - `tech-stack.md`: Gate review, Run history (`edit_counts`), Run console → Figures, Builder canvas → Versions, Start and settings (template card), Audit log, and decisions-log rows;
  - `design-language.md`: a six-tile stat strip;
  - `roadmap.md`: the 14.3 row's plan link;
  - a `CHANGELOG.md` entry.

### Out of scope

- A runs-list column or filter for the share edited (20.6, workspace metrics).
- A chart of the share over time. The weekly list is text; charts come with 20.6 or the Evals page (17.4).
- A live preview of the share in the review sheet before approving.
- Workspace-wide or cross-workflow metrics, such as the share approved without edits across workflows (20.6).
- Counting edits a person makes after the PR is opened, on GitHub (18.5 and 18.6 read PRs).
- Backfilling approvals made before this phase. They stay `null` and show nothing.
- A rerun from a step (12.4) inheriting the original run's counts. A rerun counts only its own approvals.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Which lines are the agent's | 14.2's `why` ranges with a `call` as last writer, with a plain-diff fallback recorded per file | Chosen in the interview. On a loop gate, an earlier pass's gate edit, the merge or an unrecorded write is not the agent's work, and counting it would understate the share edited. The fallback keeps gates without `why` (or cut at 200 ranges) countable, and says so rather than guessing (principle 8). |
| Formula | `(edited + added) / (agent + added)` | It is bounded between 0 and 1, it reads as "share of the final agent-or-person lines a person wrote", a pure insert by a person is not lost, and a rewrite is never counted twice (once removed, once added). |
| Where it is counted | In `record_approval` (API, store), from the stored `gate_waiting` payload and the edits | Chosen in the interview. The store already holds `before`, `after`, `why` and the edits in one transaction, so there is no worker or event change, and the count is written with the approval it describes. |
| Where it is stored | `approvals.edit_counts` per gate; `runs.edit_counts` totals | Per gate for audit and later metrics. Per run like `protected_attempts`, so `GET /runs` never scans approvals. `run_learning` is written only when a run ends and has no template id, so the history reads `runs`. |
| Approvals with no edits | Counted, at 0% | "Approved untouched" is the signal 20.6 needs; leaving them out would inflate the share. |
| Line comparison | Exact after normalising line endings | Monaco on Windows may turn `\n` into `\r\n`. Whitespace changes are real edits. |
| Workflow identity in history | `workflow_id` (by version and week) or `template_id` (by week) | Runs from a template have no stored version (5.7). A workspace template's runs are stored-workflow runs (9.9). |
| History view | Text: a stat strip, a weekly list, a figure per version | The "Done when" needs the history shown, not charted. Charts wait for 20.6 and 17.4, so no chart library is added. |

## Open questions

- None blocking. The weekly window (12) and the 30-day figure are set here and checked against the real Copilot run's screens.

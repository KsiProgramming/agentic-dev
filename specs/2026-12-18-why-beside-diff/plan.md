# Plan: Why beside the diff

The order is contract first, then the engine, then the worker and the API, then the web. After each group, the project still builds and every test passes.

## 1. Contract in the specs

- [ ] `tech-stack.md` → Gate review (API contract): document `why` on an editable `changes` entry:
  - `ranges: [{start, end, last, touched, touched_more}]` on the `after` side (1-based, inclusive);
  - `removed: [{after_line, last, touched}]` for deletion anchors;
  - `files_calls` for a file without contents;
  - a ref is `{kind: call | gate_edit | merge | unrecorded, run_id?, step?, seq?, call_id?, note?, pass?}`;
  - caps: 200 ranges a file, 10 touching refs a range plus a count.
- [ ] `tech-stack.md` → Saved branches: each version's `changes` entries carry `why`, computed when the version is saved. `GET /runs/{id}/changes` returns it.
- [ ] `tech-stack.md`: add `GET /runs/{id}/turns/{seq}`: `{run_id, step, seq, events}` (the turn's events; `repo.write_file` `content` cut to its first 20 lines plus a count), `404 turn_not_found`.
- [ ] `tech-stack.md` → Run console → Review sheet: the hunk markers, the "Why" list and the turn panel. Do the same for the Inbox and the changes sheet.
- [ ] `design-language.md`: "Why in a diff" (a zone's contents, tokens, never focusable; the list is the path).
- [ ] Decisions-log rows: replay vs. record at write time; line ranges vs. hunks; labelled kinds.

## 2. Engine: line attribution (`agentic_engine.provenance_lines`, pure)

- [ ] `WriteCall` (`run_id`, `step`, `seq`, `call_id`, `path`, `content`, `note`) and `GateEdit` (`gate`, `pass`, `path`, `content`).
- [ ] `attribute(before, after, writes, *, merged=False) -> Why`:
  - replay each write with `difflib.SequenceMatcher` over lines, carrying each line's origin and history;
  - then diff the replayed text against the real `after`: lines that do not match become `merge` when `merged`, else `unrecorded`;
  - group contiguous lines with the same origin into ranges, anchor deletions, and apply the caps.
- [ ] `turn_note(events, call_seq) -> str`: the last note before the call in its turn, else the intent, else the mechanical line; plain text, cut to 200 characters.
- [ ] `writes_for(branch, events, spec, runs)`: pick the calls that reach a branch:
  - the writer key in every loop pass;
  - `start_from` writers;
  - an orchestrator's task writers for its integration branch;
  - the original run's carried steps for a rerun (`rerun_of` chain, steps before `rerun_from`);
  - successful calls only (a `tool_result` that is not `is_error`).
- [ ] Unit tests (`packages/engine/tests/test_provenance_lines.py`), as listed in validation.md.

## 3. Worker: compute `why` at the gate and at save

- [ ] `agentic_worker.review`: after `branch_file_changes`, read the run's write calls (and the original run's for a rerun) and approvals' edits from the store, then add `why` to each editable entry. The `SandboxGateReview.changes` path then puts it in `gate_waiting`.
- [ ] `agentic_worker.branches` (`SandboxBranchSaver`): do the same for a version's `changes` before `save_branch`.
- [ ] Failure is contained. A `why` that cannot be computed leaves the key out and logs `why_error`. The gate and the save go on.
- [ ] `agentic_store`: `write_calls(run_id, steps=None)`, a query over `tool_call` and `tool_result` events with name `repo.write_file`. It reads only the needed columns and never the whole log twice.
- [ ] Worker tests with the fake sandbox and runtime: a gate payload carries `why` for a writer, a loop's second pass and an integration branch.

## 4. API

- [ ] `agentic_api.runs.models`: `WhyRef`, `WhyRange`, `WhyRemoved` and `FileWhy`, optional on the change models of `GET /runs/{id}/gate` and `GET /runs/{id}/changes`.
- [ ] `GET /runs/{run_id}/turns/{seq}` in `routes.py`: find the step and its turn bounds (by the same rule as the client's `agentTurns`: from the step's start or its previous answer to its next answer), cut write contents, and return `404` otherwise.
- [ ] Regenerate the OpenAPI client types for `web/`.
- [ ] API tests run from `packages/api`.

## 5. Web: markers, list and turn panel

- [ ] `@/runs/why` (`why.ts`): `hunkWhy(lineChanges, why)` joins Monaco's `getLineChanges()` with the ranges and anchors, giving each hunk its last ref and touching refs (newest first). `refLabel(ref)` returns the step, "Edited at the gate", "From the integration merge", "No recorded write" or "Written in run <id8>".
- [ ] `why-zone.ts`: a view zone above each hunk on the modified side (step in mono, note via `textContent`, "N turns"). Tokens only, never focusable, beside the 13.6 comment zones in `diff-view.tsx`.
- [ ] `WhyList` (`why-list.tsx`): per file, one row per hunk with its line range, `refLabel`, note and an "Open turn" button. Selecting a row reveals the hunk. It has the three states.
- [ ] `TurnPanel` (`turn-panel.tsx`):
  - fetches `GET /runs/{id}/turns/{seq}` and renders the turn with the existing `agentTurns` and `WorkBlock` (read-only) with the call highlighted, then the answer through `AgentMessage`;
  - lists every touching turn, each openable;
  - has a "Open in console" link (`?step=&tab=activity`);
  - has `LoadingState`, `ErrorState` (Retry) and an empty state for a `gate_edit`, `merge` or `unrecorded` ref ("No agent turn wrote these lines." and why).
- [ ] Wire into `GateFilesView` (dock sheet and Inbox review) and `RunChangesSheet`:
  - from 1024 px the panel opens beside the diff;
  - below 1024 px it replaces the diff, with "Back to the diff";
  - `Esc` closes the panel first, then the sheet.
- [ ] Vitest for `why.ts`, `WhyList` and `TurnPanel`. Run `pnpm lint`, `pnpm typecheck` and `pnpm test`.

## 6. E2E, real run and wrap-up

- [ ] Playwright:
  - open the waiting gate's review, open a hunk's turn by keyboard and by click, and see the note as text;
  - do the same from the Inbox and from "View changes";
  - axe passes in `a11y.spec.ts`;
  - add layout screenshots at 375 and 1440 px, light and dark, in `layout.spec.ts`.
- [ ] A real run with GitHub Copilot (several files, two writes to one file, a gate), read at the gate in the console. Record what was checked in the PR. If it shows a bug the tests missed, add an entry to `specs/lessons.md`.
- [ ] `CHANGELOG.md` entry under `## [Unreleased]`. The roadmap row's plan link is added; CI marks the phase done.

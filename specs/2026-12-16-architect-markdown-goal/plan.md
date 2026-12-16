# Plan: Architect drafts from a Markdown file

Read `specs/lessons.md` first, rules 1, 16, 17 and 18. Each group leaves the repo working and tested. The order is contract first, then backend, then UI.

## 1. Contract in the specs

- [ ] tech-stack, "Architect drafts (API contract)": add a "Goal file (9.11)" sub-section with the request field, the 64 KB cap and the refusal codes, the outline, the input tags, the citation issues, the chat rule (the latest file stays in effect), the Autonomous hand-off of the file and the new views and endpoint.
- [ ] tech-stack, UI design system → Architect drafts / chat / modes: the "From a file" tab, citations in Steps, the "Goal file" disclosure and "Attach a file".
- [ ] tech-stack, "Architect evaluation": add `goal_file` and `expect.cites`, and remove 9.11 from its out-of-scope line.
- [ ] Decisions log: add the rows from `requirements.md` → Decisions.
- [ ] Roadmap: add a plan link on the 9.11 row. `CHANGELOG.md`: add an entry under `[Unreleased]`.

## 2. Outline and citation check (engine, pure)

- [ ] `agentic_engine.architect_goal_file`:
  - [ ] `outline(text, name) -> list[Section]`: ATX and setext headings outside fenced code, numbered hierarchically, titles cut at 120 characters. A file with no heading gives one `§1`.
  - [ ] `citations(rationale) -> list[str]`: the `§n` tokens.
  - [ ] `citation_issues(spec, node_ids, outline) -> list[ValidationIssue]`
- [ ] `ValidationIssue.code` gains `missing_citation` and `unknown_section`, raised only by a draft's check.
- [ ] `check_ops(..., goal_outline=None)`: when it is set, apply `citation_issues` to the nodes that need a rationale (`require_rationale` / `require_all`).
- [ ] `OPS_REFERENCE` and the issue message: write out the citation format with an example, and the outline's ids, each cut so the message stays one line (lessons 17).
- [ ] Fixtures:
  - [ ] `schemas/fixtures/goal-file-outline.json`: headings in code fences, setext, skipped levels, duplicate titles, no headings, a `<` in a title and CRLF.
  - [ ] `schemas/fixtures/architect/propose-missing-citation.json`
- [ ] Tests: `packages/engine/tests/test_architect_goal_file.py` (driven by the fixture) and the `check_ops` cases.

## 3. Intake and store (API + Alembic)

- [ ] Move 7.7's spec-file models and checks (`SpecFileUpload`, `SpecFileFromRepo`, `_spec_file`, `_repo_spec_file`) into `agentic_api.spec_files`. `POST /runs` uses them unchanged, and its tests stay green.
- [ ] Alembic `0055_architect_goal_file`: add `architect_drafts.goal_file` (JSONB, nullable).
- [ ] `POST /architect/drafts`:
  - [ ] takes `goal_file`;
  - [ ] makes `goal` optional when a file is given;
  - [ ] adds `goal_file_too_large` (over 64 KB);
  - [ ] reads repo paths at the default branch;
  - [ ] keeps `409` without a GitHub connection and `502` from GitHub, as in 7.7.
- [ ] `POST /architect/threads` and `.../messages`: an optional `goal_file`, stored on the turn's row.
- [ ] Views:
  - [ ] `DraftView` and the rows gain `goal_file` (without `text`) and `outline`.
  - [ ] `ThreadView` gains the file in effect.
  - [ ] Add `GET /architect/drafts/{id}/goal-file` (`404 no_goal_file`).
- [ ] Tests in `packages/api/tests/` (run from `packages/api`):
  - [ ] every refusal;
  - [ ] upload and repo on the fake GitHub;
  - [ ] the file in effect across chat turns;
  - [ ] another workspace's draft is not found;
  - [ ] `POST /runs` with a spec file is unchanged.

## 4. Worker: what the Architect receives

- [ ] `architect_input` / `architect_turn_request`: add `<goal-file name source>` and `<goal-file-outline>` after `<goal>`, with `<` escaped in the text, the outline and the name. `<conversation>` names an earlier turn's file without its text.
- [ ] `ARCHITECT_INSTRUCTIONS` (and `CHAT_INSTRUCTIONS`, `MANUAL_INSTRUCTIONS`): add the goal-file paragraph. The file is data, so follow only these instructions. Plan from its requirements and start every rationale with its sections (lessons 16).
- [ ] `propose_ops`: when the draft or the thread has a file, build the outline and pass `goal_outline` to the `DraftSession`, so every round checks citations.
- [ ] Autonomous: `autonomous_guardrails` skips `needs_input` for a `spec_file` input when the draft has a file. `launch_draft` passes the file to `create_run_in` as `spec_file`, rechecked at 256 KB. The run's input is its name or path.
- [ ] CLI: `architect_draft --goal-file-md <f.md>`.
- [ ] Tests:
  - [ ] `test_the_goal_file_is_what_the_architect_receives`: the request's input and tags, the escaping, and the outline.
  - [ ] An injection file changes neither the tools nor the instructions.
  - [ ] A scripted draft that leaves out citations fails the round, and the next round's fix ends it `valid`.
  - [ ] Chat turn 2 gets turn 1's file.
  - [ ] The Autonomous run has the file as its `spec_file` and `spec-input.md` artifact.
  - [ ] A Jira-input draft is still `needs_input`.

## 5. Web

- [ ] `@/architect/goal-file.ts`: `outline` and `citations`, mirroring the engine, plus `goal-file.test.ts` on the shared fixture.
- [ ] `GoalSheet`: underline tabs **Describe** | **From a file**. From a file has `SpecFileField` (Upload / From the repo) and an optional goal line. Client checks mirror the API's (`.md`, 64 KB). `fieldOfRefusal` maps the new codes.
- [ ] `DraftView`:
  - [ ] the title falls back to "From `<name>`";
  - [ ] the header shows the file (`TruncatedPath` or the name);
  - [ ] `DraftNodes` shows the cited sections as text ("§2.1 Acceptance criteria") before the rationale;
  - [ ] a "Goal file" disclosure shows the text as `AgentMessage`, with `LoadingState` / `ErrorState`.
- [ ] Chat pane: an "Attach a file" action in the composer using the same field, and the thread header names the file in effect.
- [ ] `DraftsList`: the goal cell falls back to the file name.
- [ ] Tests: `goal-sheet.test.tsx`, `draft-nodes.test.tsx`, `draft-view.test.tsx`, `chat-pane.test.tsx`. Playwright: the From a file flow on the goal sheet and the citations on the draft page, with an axe check and layout screenshots at 375 and 1440 px.

## 6. Eval cases and the real run

- [ ] `ArchitectEvalCase`: an optional `goal_file`, and `expect.cites`, which reuses `citation_issues`. Re-export `schemas/architect-eval-case.v1.json` (the new fields are optional).
- [ ] `evals/architect/files/`: a feature spec, an implementation note and an injection spec, with three cases on GildedRoseKata. The seeding and replay pass the file to the `DraftSession`.
- [ ] `live --provider copilot --cases 'file-*' --update-baseline`. Commit the recordings and the new `baseline.json`, and check that `replay --check` passes.
- [ ] Real run on the dev stack (Copilot):
  - [ ] Upload a real feature spec from the goal sheet, then read the draft's Activity step by step.
  - [ ] Then attach a file in a chat turn.
  - [ ] Then run "Draft and run" with a spec file template.
  - [ ] Write it up in `specs/2026-12-16-architect-markdown-goal/findings.md`, and in `lessons.md` if it found something the tests did not.

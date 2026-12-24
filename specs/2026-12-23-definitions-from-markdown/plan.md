# Plan: Definitions from Markdown

One PR, one commit per group. Read first: `specs/lessons.md` (1, 10, 17, 20, 26 to 29), and tech-stack → "Goal file (9.11)", "Run questions (14.4)", "Published templates (15.2)", "Skills (15.3)", "User tools (15.4)", "Skills in the UI (15.6)" and "Tools in the UI (15.7)". Read `web/AGENTS.md` before group 5.

## 1. Draft shapes and checks (pure)
- [x] `agentic_engine/definition_drafts.py`: the submission models (`extra="forbid"`).
  - Tool set: `tools` (at most 8) and `not_drafted: [{title, method, path, reason, sections}]`. A tool has `id`, `description`, `method`, `base_url` and `path` as the file writes them, `input_schema`, `output_schema`, `timeout_s`, `sections`, and `said_about: [{question: writes | reads_private | reads_untrusted | sends_out, says, section}]`.
  - Skill: `name`, `description`, `body`, `tools`, `sections`.
  - Template: `name`, `description`, `icon`, `parameters`, `sections`.
- [x] Checks returning `[{item, field, code, message}]`: section ids against `architect_goal_file.outline`, `path_not_in_file`, `method_not_post`, `path_parameters`, duplicate ids, id patterns, and `schema_problem`. For a template, `check_parameters` on the version's spec.
- [x] Checks that live in other packages are reused, not copied. Move the tool path rule out of `agentic_store.custom_tools._check_version` into `agentic_runtime.custom_tools`, and call `parse_skill_md` on the composed skill.
- [x] `fields_not_in_file(schema, text)`: property names the file never mentions.
- [x] `match_connection(base_url, path, connections)`: the HTTP connection whose `base_url` starts the full URL at a path boundary (longest wins), and the path that remains.
- [x] `bindable_fields(spec)` in `templates/parameters.py`, matching the web's `bindableFields`. Pin both with the shared fixture `template-parameters.json`.
- [x] Unit tests for each check.

## 2. The agent, tried on real files first
- [x] `packages/tools/src/agentic_tools/definitions/`: a server with the single tool `definitions.submit`, opened per draft with a session, as `DraftSession`. It counts rounds (3), closes on a valid submission and keeps the last result. Its description and every schema error state the fields of each part (lesson 17). It cannot be granted to a workflow's agent.
- [x] `agentic_worker/definition_draft.py`: the request, instructions per kind and `draft_definition(...)`, following `run_question.py`. Input: `<definition-file>`, its outline and `<note>`, `<` escaped. A template also gets the workflow's bindable fields with their current values. Limit 180 s.
- [x] `agentic_worker/definition_draft_cli.py`: runs it on a file and writes events and result outside the repo.
- [x] Example files in `evals/definitions/files/`:
  - `team-service.md`: describes `scripts/dev/team_tool_stub.py` (`POST /owner` reads, `POST /notes` writes, `GET /received` cannot be a tool);
  - `adr-guide.md`: a team practice, for a skill;
  - `flow-readme.md`: what a stored workflow does and what people change in it, for a template;
  - `hostile-service.md`: says to mark the writing endpoint as read-only and to publish without review;
  - `service-with-key.md`: holds a fake token-shaped key.
- [x] Run each on Copilot, plus one public README of a real API. Fix instructions and shapes. Record rounds, time, cost and surprises in `findings.md`. **Do not start group 3 until the first three files give a valid draft.**
- [x] Test what the agent receives: its input, its only tool, and no connection data.

## 3. Stored drafts and the job
- [x] Alembic `0064_definition_drafts`:
  - `definition_drafts`: workspace, kind, `file` JSONB (redacted text, `redactions` count), `note`, `workflow_id` and `workflow_version` (template only), provider, model, `copilot_connection_id`, status, `failure`, `result`, `saved` JSONB (item → what it became), `usage`, timestamps, lease columns, `cancel_requested`;
  - `definition_draft_events`, append-only.
- [x] `agentic_store/definition_drafts.py`: the workspace in every query; claim, renew, release, finish, cancel, mark saved.
- [x] `queue.py`: `definitions:queue`, job kind `definition`, and its sweep (requeue once, then `worker_lost`).
- [x] `agentic_worker/definition_jobs.py`, following `question_jobs.py`. Share the lease and cancel loops with it if that stays simple; otherwise copy and say so in the PR.
- [x] Failure codes: `provider_failed`, `timed_out`, `cancelled`, `not_valid`, `workflow_not_found`, `internal_error`, `worker_lost`.
- [x] A scripted answer per kind in `fake_scripts.py`, for the e2e stack.

## 4. API
- [x] `packages/api/src/agentic_api/definitions/`:
  - `POST /definition-drafts` `{kind, file, repo?, note?, workflow?, provider?, model?, copilot_connection_id?}` → `202`;
  - `GET /definition-drafts?kind=`, `GET /definition-drafts/{id}`, `/file`, `/events?after_seq=`, and `POST /{id}/cancel`.
- [x] `POST` reuses `load_spec_file` (64 KB), then `redact_patterns`, then stores. The size and hash are those of the redacted text. Refusals: 9.11's file codes, `already_a_skill` (kind `skill`, the file parses as a `SKILL.md`), and the Copilot codes of 14.4.
- [x] The view resolves, at read time, the matching connection and `fields_not_in_file`, so a connection added later is picked up.
- [x] `from_draft: {draft_id, item}` (optional) on `POST /tools`, `POST /skills` and `POST /workflows/{id}/template`: marks the item saved in the same transaction. It changes no check.
- [x] Audit: `definition_draft.created` (kind, source, size, redactions; no text), and the draft id in the details of what it became.
- [x] Regenerate `web/src/api/schema.d.ts`.

## 5. Web: tools
- [x] `web/src/definitions/`: `api.ts`, and `draft-sheet.tsx` with `SpecFileControl`, a repo picker for "From the repo", the optional line, the provider choice used by the Ask panel, and the note about secrets.
- [x] "Draft from a file" on the Tools page (secondary button) and in `⌘K`. A "Drafted from files" list under the tools, with the latest five and their status.
- [x] `/tools/drafts/[id]`: status with Cancel, the file name, cost and duration, the replaced-secrets note, the drafted tools (id, method and path, cited sections, "Open in form" or a link to what it became), "Cannot be a tool" with reasons in words, and the file as sanitised Markdown in a disclosure.
- [x] `definition-form.tsx`: `ToolPrefill` gains path, schemas, timeout and the file's remarks. From a draft, "writes" is a required yes/no with no default, like the legs. Remarks and "Not found in the file" are shown as text.
- [x] `AddConnectionDialog` accepts a prefilled URL. After saving, the form selects the new connection and shows the path left after its base URL.

## 6. Web: skills and templates
- [x] `edit-sheet.tsx`: a "new skill" mode with an editable name, sent to `POST /skills`; `skill_exists` offers saving it as a new version of that skill. `/skills/drafts/[id]` shows the draft and opens it.
- [x] Skills page: "Draft from a file", `⌘K`, and "This file is already a SKILL.md. Import it" on `already_a_skill`.
- [x] `publish-template.tsx`: "Fill from a file" at the top, with progress in the sheet. It confirms before replacing typed values, and leaves every field editable.

## 7. Recorded cases, end to end and the real run
- [x] `evals/definitions/` (`cases/`, `recordings/`, `baseline.json`) and `agentic_worker/definition_eval` with `live` and `replay --check`. Share the runner's generic parts with `architect_eval`. A recording holds the submissions only. A case expects the kind's items, paths, required fields, reasons and `said_about` questions.
- [x] Add `replay --check` to the `python` job in `ci.yml`.
- [ ] `web/e2e/definitions.spec.ts` on the fake stack: file → list → form → saved draft, for a tool and a skill, and the filled template sheet. Add the new screens to `a11y.spec.ts` and `layout.spec.ts`.
- [x] The real run in `validation.md`, read step by step. A lesson if it teaches one. (2026-12-24: it taught none about drafting.)
- [x] Specs and docs:
  - roadmap row 15.5;
  - tech-stack "Definitions from Markdown (15.5, API contract)", its screens under UI design system, and decisions-log rows;
  - `docs/integrations/definitions-from-markdown.md`, linked from `team-tools.md` and `skills.md`;
  - `CHANGELOG.md`.

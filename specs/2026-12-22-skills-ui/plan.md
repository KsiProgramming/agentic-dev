# Plan: Skills in the UI

One PR, one commit per group. Before group 2, read `web/AGENTS.md`, tech-stack → "UI design system" and "Tools in the UI (15.7)", `design-language.md`, and `specs/lessons.md` (21 and 24 to 28).

## 1. API gaps, the rerun fix and the contract
- [x] `agentic_store.skills.list_skills` and `SkillSummaryOut`: add `files` (count, latest version) and `published: {version, description, tools} | null` (highest published version). Keep `published_version`. One query, not one per skill.
- [x] `GET /skills/{skill_id}/used-by` (`listSkillUses`): a store function beside `list_callers`, over `_latest_versions`. It needs node ids, which `skill_refs` does not give: add a small walker in `agentic_engine/spec/skills.py`. Sorted by name; `404` for another workspace's skill.
- [x] `agentic_store/rerun.py`: check skills when a changed path starts with `skills` (including `skills[0].version`) or `tools`. Write the failing test first.
- [x] Agent manifest (`agentic_engine/nodes.py`): `skills` gets `ui:field: skills`, is no longer advanced, and follows `tools` in `ui:order`. Re-export any generated schema or fixture.
- [x] Tests in `packages/api/tests/test_skills.py` (run from `packages/api`), the store and the engine. Regenerate `web/src/api/schema.d.ts`.

## 2. Skills section, list and import
- [x] `components/shell/nav.ts`: "Skills" after Tools (`BookOpenIcon`), `/skills` in `READABLE_IDS`. `command-palette.tsx`: "Import skill" (`/skills?import=1`) and skills by id.
- [x] `web/src/skills/api.ts`: query hooks and error codes, as `web/src/tools/api.ts`.
- [x] `web/src/skills/read-files.ts` (pure): chosen files → `{skill_md, files, left out, refused}`.
  - Strip the chosen folder's name from each path. Require one `SKILL.md` at its root.
  - Decode with `TextDecoder("utf-8", {fatal: true})`. `File.text()` replaces bad bytes silently, so a binary file would be stored broken.
  - Leave out `.git/` and `.DS_Store`. Apply the 15.3 caps before reading a file's content.
- [x] `web/src/app/skills/page.tsx`, `skills-view.tsx`, `skills-list.tsx`: `PageHeader`, table and cards, three states.
- [x] `import-sheet.tsx`: file or folder, the file list, the needed-tools checklist (the agent manifest's tools without `custom.*`), server codes mapped to their part, and `skill_exists` → "Import as a new version". It opens the skill's page when done.

## 3. Skill page: versions, edit, compare, publish, used by
- [x] `web/src/app/skills/[id]/page.tsx` and `skill-view.tsx`: version list and tabs Contents, Compare and Used by. The selected version and tab live in the URL.
- [x] Reuse 15.7's `VersionList` and `PublishDialog` by moving the shared part to `web/src/components`; do not copy them.
- [x] Contents: description, needed tools, body and `.md` files through the sanitised Markdown component, other files as text, loaded when opened. A note that scripts are stored and never run.
- [x] `edit-sheet.tsx`: loads the version's files, then edits description, body (Write and Preview), tools and files. `compose-skill-md.ts` (pure) writes the frontmatter with a JSON-quoted description, which is valid YAML. A file that fails to load blocks Save, so no file is dropped by accident. Closing with changes asks first.
- [x] `compare-view.tsx`: skip files whose `sha256` is equal, fetch the text of the rest, and show them in a read-only `DiffView` (`next/dynamic`), inline below 1024 px. "No differences" when equal.
- [x] Used by: workflow, nodes, pinned version, and "vM available" when the pin is older.

## 4. Picker in the side panel
- [ ] `web/src/workflows/form/skills-field.tsx`, registered as `skills` in `form/theme.tsx`. It gets the published skills, the node's `tools` and a grant callback through `formContext`.
- [ ] Attach, remove and "Use vM" are ordinary `skills` changes. "Grant N tools" is one edit on `tools`, so it is one undo step.
- [ ] A pin that is not the latest published version reads that version's own needed tools (`GET /skills/{id}?version=`).
- [ ] `rerun-from-step.tsx` passes the same context. With no workspace, or when the list fails to load, attached skills are still listed and removable.
- [ ] Tests beside `side-panel-tools.test.tsx`.

## 5. Activity
- [ ] `runs/timeline.ts`: `step.skills` from `node_started`, and `skill_loaded` kept on the step.
  - Join a load to its call by node, tool, skill and path, never by order. Each load is used once.
  - A load with no call yet shows as its own line, and folds into the call when that arrives.
  - `skill_loaded` has no `item`: for a map, use the running item whose call matches.
- [ ] `runs/console/skills-note.tsx`, beside `RulesNote` in `work-block.tsx`.
- [ ] `tool-describe.ts`: `skills.load` and `skills.read_file`, including the group summary ("Loaded 1 skill, read 2 skill files").
- [ ] Timeline tests from recorded events in both orders: load before call (Copilot) and after. Take the Copilot order from a real run.

## 6. End to end, real runs and specs
- [ ] `web/e2e/skills.spec.ts` on the fake stack, needing no outside service so that CI runs it: import a folder, publish, attach from the side panel, "Grant", validate with no issue; then edit, compare, publish v2, "Use v2", Used by. Activity through mocked events, as `why-mock.ts`.
- [ ] Add `/skills`, the import sheet, `/skills/[id]` (each tab) and the picker to `a11y.spec.ts` and `layout.spec.ts`.
- [ ] Two real Copilot runs of the flow built in the UI (see `validation.md`), read step by step. A new lesson if they teach one.
- [ ] Specs and docs in the same PR:
  - tech-stack: "Skills in the UI (15.6)", the two API additions in the 15.3 contract, and decisions-log rows;
  - `docs/integrations/skills.md`: a short guide for tech leads, as `team-tools.md`;
  - `CHANGELOG.md` under `[Unreleased]`, with the rerun fix under Fixed.

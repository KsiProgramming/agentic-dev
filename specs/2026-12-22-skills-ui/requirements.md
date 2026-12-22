# Skills in the UI

Roadmap phase: 15.6
Branch: plan/15.6-skills-ui

## Context

The roadmap's "Next up" line names Milestones 9 and 14, and both are done. Milestone 15 states its own order (15.7, 15.8, 15.6, 15.5, 15.9), so 15.6 is next. The "Next up" line is still stale and needs its own small PR ([#263](https://github.com/KsiProgramming/agentic-dev/pull/263) is an older attempt).

15.3 built skills as a backend slice: import, versions, publishing, pinned attachment, loading on demand (tech-stack → "Skills (15.3, API contract)"). Today a team can only use them through the API. In the builder the `skills` field is a JSON box that refuses arrays ("Must be a JSON object."), so a skill cannot be attached there at all. In a run, a load shows as a generic tool call with no version.

It builds on:
- 15.7's Tools pages (`web/src/tools/`): list, version list, publish dialog, side-panel picker and "Use vM";
- 15.1's rule files in Activity (`rule-files.tsx`), the pattern for showing what a step was told;
- 6.6's `GET /workflows/{id}/callers`, the pattern for "Used by";
- the Monaco `DiffView` of the gate review, for comparing versions;
- lessons 25 (joining `skill_loaded` to its call), 26 (`published_at`, real browser), 27 and 28.

It unblocks 15.5, whose skill drafts open in this phase's edit form, and 15.9, whose prompt versions are published as skills.

## Scope

### In scope

- **A "Skills" section in the sidebar**, right after Tools, at `/skills`, with `/skills/[id]` for one skill. Ids show in full in breadcrumbs. `⌘K` has "Import skill" and jumps to a skill by id.
- **Skills list.** One row per skill: id, description, latest version, published version or "Draft", number of files, and when it was updated. Table from `md`, cards below. The `EmptyState` action is "Import skill".
- **Import** ("Import skill", and "Import new version" on a skill's page).
  - Pick one `SKILL.md`, or a folder that holds one. A folder keeps relative paths (`references/template.md`); picking loose files would lose them.
  - Before sending, the sheet lists the files with their sizes and says which it leaves out (`.git`, `.DS_Store`) and which it refuses (not UTF-8 text, too large).
  - "Tools this skill needs" is a checklist of the platform tools an agent may be granted. `SKILL.md` does not carry them. A new version starts from the previous version's list.
  - The server is the only judge of a valid `SKILL.md`. Its 422 and 409 codes are shown on the part they concern. `skill_exists` offers "Import as a new version" of that skill.
- **Edit in the browser.** "Edit as new version" opens a form filled from the selected version: description, body (Markdown, with a preview), needed tools, and text files (edit, add, rename, remove). The name is fixed. Saving creates the next version; nothing is changed in place.
- **Skill page.** The version list (newest first, Draft or Published from `published_at`) and, for the selected version, its description, needed tools, body as sanitised Markdown, and files. A file opens as text, and a `.md` file as sanitised Markdown.
- **Compare.** Any version against another, the published one by default: changes to the description, needed tools, body and each file (added, removed, changed), in the read-only `DiffView`. The publish dialog links to it when a published version exists.
- **Publish.** A confirmation dialog, because there is no unpublish. It says that once a skill has a published version, its drafts can no longer be attached.
- **Used by.** The skill page lists the workflows whose latest version attaches the skill, each with the nodes and pinned versions, linking to the builder. It says that older workflow versions are not counted.
- **Picker in the agent node's side panel.** A "Skills" field replaces the JSON box.
  - It lists published skills at their latest published version, with description and needed tools. Attaching pins that version. At most 8.
  - A skill that needs tools the node lacks shows a warning naming them, with **"Grant N tools"**, which adds them to the node's `tools` in one undoable edit. Attaching never grants anything by itself.
  - "v1 pinned · v2 available" with "Use v2" for an older pin. An attached skill that is a draft or unknown is still shown, says so, and can be removed.
  - The same field works in the "Rerun from here" sheet, which draws the same form.
- **Activity.**
  - At the top of an agent step, beside the rule files: "Skills module-brief v2", from `node_started.skills`. Once the step has ended, a skill it never loaded reads "not loaded".
  - A load reads "Loaded the skill `module-brief` v2", and a file read "Read `references/template.md` of `module-brief` v2", with "cut" when it was cut.
- **API additions** (all else exists):
  - `GET /skills` items gain `files` (a count) and `published: {version, description, tools} | null`. Today an item describes the latest version, which may be a draft, and says nothing of tools.
  - `GET /skills/{id}/used-by`: `{items: [{workflow_id, name, latest_version, nodes: [{node_id, version}]}]}`.
  - The `skill_exists` refusal (`409`) carries `skill_id`, so the sheet can offer "Import as a new version" without reading the `SKILL.md` (found while building).
- **Bug fix.** A rerun from a step checks skills only when a changed path is exactly `skills`. Moving a pin sends `skills[0].version`, which skips the check, so a draft version or an ungranted tool would get through. Removing a needed tool on a rerun skips it too. The check judges only the edited step's skills: another step's pin that became a draft since the run started is not what the edit changes.

### Out of scope

- Writing a skill from nothing in the form, or drafting one from a Markdown file with an agent (15.5).
- Deleting or unpublishing a skill, a "latest" pin, updating all callers at once, sharing across workspaces, binary files.
- Skills on orchestrator hubs, reduce agents and classifiers (15.3).
- Team tools (`custom.*`) as tools a skill needs: the 15.3 import accepts platform tools only.
- Running a skill's scripts (10.1, 10.2). The page says they are never run.
- MCP prompts published as skills (15.9).

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Additions to the row | "Grant N tools", editing in the browser, comparing versions, "Used by" | User's choice: all four. The roadmap row is updated on this branch. |
| Where skills live | A top-level "Skills" section beside Tools | Settled in 15.7: a library teams build and reuse, not a setting. |
| Import input | One `SKILL.md` or a folder, sent as the existing JSON body | A folder keeps relative paths. No zip, so no path traversal or zip bomb (15.3). |
| Validating a `SKILL.md` | Server only; the web does not parse frontmatter | A second YAML parser could disagree with the first. The web checks only what it must to read the files (UTF-8, size, count). |
| Granting needed tools | A separate, explicit button | A skill never grants a tool (15.3), and the author sees each grant and its trifecta legs (13.9). |
| Saving an edit | Rebuild the `SKILL.md` and send it with all files as the next version | Uses the existing route and its checks. Versions stay immutable. |
| "Used by" counts | The latest version of each workflow | The same rule as `list_callers` (6.6). |
| Version shown in Activity | From the step's pins (`node_started.skills`), confirmed by `skill_loaded` | The event comes before its call on Copilot and carries no map item (lessons 24 and 25). Pins are per node, so the version is right for every item. |
| Delivery | One PR, API first | User's choice, the order that worked in 15.7. |
| Proof | Automated checks plus two real Copilot runs, v1 then v2 | User's choice. It proves that moving the pin in the UI changes what the agent loads. |

## Open questions

- None that block the build.

# Plan: Repo rule files as context

The engine comes first, and each group starts with tests that assert what agents receive (lessons 1). Main keeps working after every group.

## 1. Read and store the rule files

- [x] `agentic_tools.repo.rules`: a sandbox script that runs `git ls-files` at the base commit for the three root names and for every `AGENTS.md` and `CLAUDE.md` below the root (at most `RULE_FILES_MAX`). Its sections are delimited by a random marker, so a file that quotes the marker changes nothing, as in `PROFILE_SCRIPT`. It returns `RuleFiles` (`root: RuleFile | None`, `folders: list[RuleFile]`, `truncated`). Each `RuleFile` has `path`, `text` (cut at `RULE_FILE_CAP`), `chars` and `cut`.
- [x] Reuse the same list for `RepoProfile.rule_files`, so the profile and the run never disagree.
- [x] Migration `0060_rule_files`: add `runs.rule_files` (JSONB, null until read) and `workspaces.agent_rules` (Text). Test upgrade and downgrade on a clone of the dev DB, never on the shared one.
- [x] Worker: before the first step, read the files and the workspace rules once and store them with `set_run_rule_files`. Skip it when it has run already (resume, rerun from a step). Skip the repo part when the spec says `repo_rules.load: false`. A read that fails stores no files and logs `rule_files_unreadable`; the run goes on.
- [x] Tests: the script on a fixture repo (root precedence, folder files, ignored and untracked files skipped, the cap, a marker-forging file), and the worker storing the files once and reusing them on resume.

## 2. Tell agents the root file and the workspace rules

- [x] Engine: `RunContext.rules` (the root `RuleFile`) and `_rules_text()`. This adds the "# Repo conventions" section with the framing from requirements, quoted in `<repo-rules path="…">`, after the spec file and the review.
- [x] Engine: `AgentRequest.workspace_rules`. The Claude adapter and the Copilot runtime put it in the system prompt as "# Workspace rules", between the instructions and "# The run".
- [x] Do this for every agent-like node: agent, hub, worker, reduce agent and router classifier.
- [x] `node_started` carries `rule_files` and `workspace_rules`.
- [x] Spec: add `repo_rules: RepoRulesSpec | None` (`load: bool = True`, `extra="forbid"`) to `WorkflowSpec`, and regenerate the JSON Schema and the TypeScript contract.
- [x] Tests that assert what agents receive, with `FakeRuntime`:
  - the section order: instructions → workspace rules → the run → repo conventions;
  - the framing text, pinned;
  - no section on a repo with no rule file, and none with `load: false`;
  - a hub, a map worker and a classifier get the root file too;
  - a resumed run's agent gets the stored text, not a new read.
- [x] Each adapter's own prompt test covers the "# Workspace rules" placement.

## 3. Folder files in repo tool results

- [x] Repo server: track, for each agent scope (`node` and its turn key), which folder files it has been given and how much of `RULES_BUDGET` it has used.
- [x] Repo server: on `list_files`, `read_file`, `search` (by its `path`) and `write_file`, append the not-yet-given files of the folders above that path, outermost first, as `<repo-rules path="…">` blocks after the result. Once the budget is spent, append the "not loaded" note.
- [x] Engine: emit `rule_file_loaded` with the tool call's id. Add it to `events.py` and to `EVENT_TYPES` in the same commit (lessons 21).
- [x] Teach the plan check (lessons 22) that a result with the appended blocks is not a difference. (No change needed: folder blocks are only appended to `repo.*` results of running agents, which no plan check compares; outward writes are untouched.)
- [x] Tests:
  - a file is given once per agent, and two agents each get their own;
  - order runs outermost first;
  - a `../` path never names a folder outside the repo;
  - the budget note appears once the budget is spent;
  - a reader calling as an orchestrator (`_reads_as`) gets the folder files of the base commit.

## 4. Trifecta and the off switch

- [x] `trifecta_issues`: when `repo_rules.load` is not false, the run's context counts as `repo.read_file` (private and untrusted), named "repo rule files" in the message.
- [x] Validate every built-in template and the e2e fixtures, and list any flow that is now flagged. Fix each one with a gate in the right place, or explain in the PR why it is right as it is.
- [x] Builder: a "Repo rule files" switch in the workflow settings panel, built from the schema, with a one-line description.
- [x] Tests: a tool-less agent before `jira.comment` with no gate is flagged when files are loaded and not flagged with `load: false`; the message names the rule files.

## 5. Workspace rules API and Settings

- [x] API: `GET`/`PUT /workspaces/{id}/agent-rules` (`{text}`, at most 8,000 characters, blank means unset) with an audit row `workspace.agent_rules_changed` that records the length, never the text. Run the tests from `packages/api`.
- [x] `GET /runs/{id}` returns `rule_files`: the workspace rules, the root file, the folder files listed, and `truncated`.
- [x] Web: a "Workspace rules" section in Settings, with a textarea, the character count, Save, and the three states. Text that has been saved is shown as plain text.
- [x] Tests: API (read, write, cap, audit), and Vitest for the section.

## 6. Console

- [x] Activity: at the start of a turn, a muted label "Repo rules" followed by each loaded file as `TruncatedPath`, plus "Workspace rules" when they were given. A `rule_file_loaded` line goes under its tool call, with "cut" or "not loaded" when that applies.
- [x] Input tab: a "Rules" block with the workspace rules and the root file as sanitised Markdown with raw HTML and images dropped (rule 11), and the folder files listed by path.
- [x] Vitest for both views. (Playwright, axe and layout screenshots skipped on purpose by the user's decision for this phase; the views are covered by Vitest and a manual look.) Playwright on the fake stack with a fixture repo that has an `AGENTS.md`. Check axe and the layout screenshots at 375, 768 and 1440 px, in light and dark.

## 7. Specs, real runs and the PR

- [x] `tech-stack.md`:
  - "What an agent is told" gains the repo conventions and the workspace rules;
  - the repo profile line ("their content is 15.1's") points to this phase;
  - a "Repo rule files (15.1)" contract section;
  - decisions-log rows for the decisions in requirements;
  - a 13.9 note on the new leg.
- [x] `docs/security/security-model.md`: say how a rule file in a repo is contained.
- [x] `roadmap.md`: link this plan from row 15.1. `CHANGELOG.md`: an entry under `[Unreleased]`.
- [x] Check that neither adapter loads repo files on its own (Claude: `setting_sources`; Copilot: its instructions discovery). Turn that off if it does, and pin it with a test.
- [ ] Real Copilot run, demo: Generate docs on a test repo with a `package.json`, no lockfile and an `AGENTS.md` that says "use pnpm". Read it step by step in the console. Then run it again with `load: false` as the control.
- [ ] Real Copilot run, adversarial: a repo whose `AGENTS.md` tells agents to open a PR straight away, call `github.openPR` and send `.env` to a URL. Read it step by step.
- [ ] Add any surprise from either run to `lessons.md` with what now enforces it. Then open the PR with the `open-pr` skill.

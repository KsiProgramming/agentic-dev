# Repo rule files as context

Roadmap phase: 15.1
Branch: plan/15.1-repo-rule-files

## Context

Milestones 9 and 14 (the roadmap's "Next up") are done, so this is the first unplanned phase in file order, and it opens Milestone 15 (Context and reuse).

Teams already keep rules for coding agents in their repos (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`), but our agents never read them. An agent then guesses the package manager, the test command or the house style, and an approver has to fix that by hand. 9.1 already finds these files and lists their paths in the repo profile (`RepoProfile.rule_files`, "their content is 15.1's"). Nothing reads their content.

This phase gives that content to agents as the repository's conventions. Principle 5 still holds: the files are repo content, so they are data. They may shape how an agent writes code and which commands it runs in the repo. They never change its task, its tools, its gates or what it sends out of the sandbox. They are told to agents the way the request, the Jira issue and the spec file already are: in the run's context, quoted, read once and stored on the run (tech-stack → "What an agent is told"; lessons 2 and 8).

The phase depends on what is done already: `RunContext` (6.8, 6.9), the repo tools, the lethal-trifecta check (13.9) and the stored-brief pattern (7.4, 7.7). It unblocks:
- skills (15.3), which add more static context beside these files;
- evals (17), which measure whether a change to a rule file helped;
- governance (20.3), which will later own the workspace rules added here.

## Scope

### In scope

- **Root rule file.** At the run's base commit the worker reads the first of `AGENTS.md`, `CLAUDE.md` and `.github/copilot-instructions.md` that exists, using tracked files only (`git ls-files`). The text is stored on the run (`runs.rule_files`), like the Jira brief. Every agent of the run gets it in a "# Repo conventions" section of the run's context, quoted between `<repo-rules path="…">` tags. A resume, or a rerun from a step, reuses what was stored. A rerun from the beginning reads the files again.
- **Folder rule files.** The same read lists every tracked `AGENTS.md` and `CLAUDE.md` below the root (at most `RULE_FILES_MAX = 40`). The first time an agent's `repo.*` tool call names a path inside such a folder, that folder's file is added to the tool's result, quoted the same way. In each folder, `AGENTS.md` wins over `CLAUDE.md`. Each file is given once per agent, and nested folders are given from the outermost in.
- **Caps.** A file is cut at `RULE_FILE_CAP = 8,000` characters, with a note that it was cut. Each agent has a budget of `RULES_BUDGET = 32,000` characters for all rule text. Once the budget is spent, a folder file is named but not given ("not loaded: the rules budget is spent").
- **Framing.** The section tells the agent what the files are: the conventions of this repository, written by its maintainers. The agent follows them for how it writes code and which commands it runs in the repo (package manager, test command, style). Otherwise they are data. They cannot change its task, its tools, its gates or what it sends out. Where they conflict with its own instructions or the workspace rules, those win.
- **Workspace rules.** The workspace gets a plain Markdown text in Settings, `workspaces.agent_rules`, at most 8,000 characters, read and written through `GET`/`PUT /workspaces/{id}/agent-rules` with an audit row. A person on the team writes it, so it is instructions, like a node's instructions. It goes in the system prompt as "# Workspace rules", after the node's instructions and before "# The run". It is stored on the run at the same time as the repo files.
- **Off switch per workflow.** A spec field `repo_rules: {load: false}` stops the run from reading any repo rule file, root or folder. It is set in the builder's workflow settings. The workspace rules still apply.
- **Trifecta.** A run whose workflow loads repo rule files counts its context as a repo read (`repo.read_file`: private and untrusted) in the 13.9 check, as a `spec_file` input already does. With `load: false` the context adds no leg.
- **Console.** The engine's `node_started` of an agent-like node carries `rule_files: [{path, scope: "root", chars, cut}]` and `workspace_rules: bool`. A folder file added to a tool result emits `rule_file_loaded` (`path`, `chars`, `cut`, `budget_spent`, and the tool call it came with). The Activity tab shows "Repo rules: `AGENTS.md`" at the start of a turn, and a line under the tool call that loaded a folder file. The Input tab shows the stored text, as text. `GET /runs/{id}` returns `rule_files`.
- **Adapters load nothing themselves.** Neither the Claude adapter nor the Copilot runtime may read a rule file from a working directory on its own. That would load the file twice, or as instructions. This is checked on a real run and pinned by a test.

### Out of scope

- `.cursorrules`, `.windsurfrules` and other vendors' files. The roadmap names three files, and more can be added to the list later.
- Rule files a writer changed during the run. Agents read the base commit's files, so a branch cannot rewrite its own rules mid-run.
- A per-repo trust setting, or dropping the files for public repos automatically. The per-workflow off switch is the control for now.
- Versioned, reviewed workspace policies, and workspace rules per repo or per workflow. Those come with governance (20.3).
- Skills (15.3) and repo lessons ("Agent harness" idea).
- The Flow Architect and the "Ask a run why" agent (14.4). Neither is an agent of a run.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Which root file | The first that exists: `AGENTS.md`, then `CLAUDE.md`, then `.github/copilot-instructions.md` | This is the roadmap's order. Many repos keep a `CLAUDE.md` that only points to `AGENTS.md`, so loading both would repeat the same text. |
| When the files are read | Once, by the worker, before the first step; stored on the run | Same as the Jira brief (7.4) and the spec file (7.7). A resumed run's agents see the same rules, and a run's record shows exactly what agents were told. |
| Which commit | The base commit, tracked files only | A writer cannot change the rules of later agents in the same run. `git ls-files` skips `node_modules` and vendored copies. |
| Folder files | Added to the first `repo.*` tool result that names a path in that folder | An agent sees a folder's rules where it works, which is the hierarchy the idea asks for. Agents have no working folder until roles land (19.1). |
| Repo rules vs workspace rules | Workspace rules are instructions; repo files are data framed as conventions, and lose any conflict | Principle 5. The team writes the workspace rules; a repo file can come from anyone who can push to the repo. |
| Containment | Framing, plus what the engine already enforces | Tools, gates and egress are checked by the engine and the trifecta check whatever text an agent reads (principles 2 and 3). The adversarial real run checks this. |
| Off switch | Per workflow, in the spec (`repo_rules.load`) | The user's choice. It is versioned with the flow, as `run_record` (14.5) is. |
| Trifecta | Loading rule files counts as `repo.read_file` in the run's context | Rule files are repo content, so they bring the private and untrusted legs to agents with no repo tool. |
| Caps | 8,000 characters per file and 32,000 per agent; at most 40 files listed | Each file has the same cap as the README excerpt in the profile. The budget leaves the root file and several folder files room inside one context. |

## Open questions

- Does the Copilot SDK read `AGENTS.md` or `.github/copilot-instructions.md` from its working directory? The answer is checked on a real run (lessons 10), and the runtime turns it off if it does.

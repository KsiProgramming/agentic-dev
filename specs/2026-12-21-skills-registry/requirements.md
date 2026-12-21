# Skills

Roadmap phase: 15.3
Branch: plan/15.3-skills-registry

## Context

The roadmap's "Next up" names Milestones 9 and 14. Both are planned and done, and 15.1 and 15.2 are too, so this is the first unplanned phase in file order. (The "Next up" line is stale and needs its own small PR.)

Teams paste know-how such as "how we write ADRs" or "our PR conventions" into node instructions again and again. Nothing versions it or reuses it (idea "Skills usable in flows and agents"). 15.1 added the static context a repo already keeps, and 15.2 made a flow something a team can publish. This phase makes know-how a published, versioned package that a tech lead attaches to an agent node. The agent loads the package when its task matches.

It builds on:
- composites' draft → published versions (6.6);
- the pinned, resolved-once pattern of subflows (6.5);
- the workspace rules and the prompt order of 15.1 ("What an agent is told");
- the tool manifests and trifecta legs (13.9);
- the Architect's tools (9.2 and 9.3).

It unblocks:
- user-authored tools (15.4), which a skill will be able to require;
- skill drafts from Markdown (15.5);
- the screens, a new phase 15.6 ("Skills in the UI");
- evals (17), which will measure whether a skill helped.

**User's choice: a backend slice.** This phase holds the registry, import, versions, attaching, on-demand loading, the sandbox copy and the Architect's listing. The Skills page, the side-panel picker and the console's own display of a loaded skill move to 15.6. That phase is added to `roadmap.md` on this branch.

## Scope

### In scope

- **Format.** A skill is imported from a `SKILL.md`: YAML frontmatter with `name` and `description`, then a Markdown body. It may come with text files at relative paths, such as `references/adr-template.md` or `scripts/check.sh`.
  - `name` is the skill's id: lowercase letters, digits and hyphens, at most 64 characters.
  - `description` says what the skill does and when to use it, in at most 1,024 characters.
  - Other frontmatter keys are kept but ignored. `allowed-tools` is ignored because it names another product's tools.
  - The tools a skill needs are given in the import request as platform tool names (`tools: ["repo.read_file", …]`), checked against `AGENT_TOOLS`.
- **Caps.**
  - The body: 32,000 characters (`SKILL_BODY_CAP`).
  - Files: at most 50 (`SKILL_FILES_MAX`), 256 KB each and 2 MB in all, UTF-8 text only.
  - Paths are relative and normalised. Refused: `..`, absolute paths, backslashes, `.git` and anything at `SKILL.md`'s own path.
- **Registry and versions.** Skills belong to the workspace.
  - Each import of a `SKILL.md` for an existing skill is the next version. A version never changes: the table is append-only, enforced by a trigger, as `workflow_versions` is.
  - Publishing a version is recorded in an append-only publications table, as in 6.6.
  - Once a skill has a published version, its drafts cannot be attached. A skill never published can be attached at any version, as 6.6 allows for workflows. No delete or unpublish yet.
- **API.** All under `?workspace_id=`, with `404` for another workspace's skill:
  - `POST /skills` creates a skill;
  - `POST /skills/{id}/versions` adds a version;
  - `POST /skills/{id}/publish {version}`;
  - `GET /skills`, `GET /skills/{id}` (`?version=`) and `GET /skills/{id}/versions`;
  - `GET /skills/{id}/files/{path}?version=`.
  - Audit entries `skill.created`, `skill.versioned` and `skill.published` carry ids, versions, counts and sizes, never content.
- **Attaching.** An `agent` node takes `skills: [{id, version}]`, at most 8, each pinned to a version, with no "latest". Orchestrator workers are `agent` nodes, so they take skills too.
  - The field goes through the spec model, the JSON Schema, the node manifest (advanced, `ui:field: json`, until 15.6) and `setParam`.
  - Validation loads the workspace's skills before it runs, as `load_subflows` does. Its new issues:
    - `unknown_skill`;
    - `skill_unpublished`;
    - `duplicate_skill`;
    - `skill_tool_not_granted`: the skill needs a tool that the node's own `tools` does not grant. A skill never grants a tool.
  - Skills inside called subflows and composites count.
- **Resolved once per run.** `create_run` stores the run's pinned skill versions (`runs.skills`: refs per node key). Resumes and reruns reuse them, the same rule as subflows and providers.
- **Loading on demand, on both providers.** An agent with skills is told a "# Skills" section in its system prompt. It comes after "# Workspace rules" and before "# The run", and lists each attached skill's name, version and description. It also says when to load a skill: "call `skills.load` before you start when a skill's description matches your task". The engine adds two platform tools to such a node, scoped to that node's pinned skills only:
  - `skills.load {name}` returns the skill's body and the list of its files;
  - `skills.read_file {name, path}` returns one file, at most 256 KB.
  The two tools are not in `AGENT_TOOLS`, so a spec cannot grant them by hand. They are our own MCP tools, not either provider's native skills, so the same flow behaves the same on Claude and Copilot (principle 4, AC-6).
- **Framing.** A skill is written and published by a person on the team, so its body is instructions, like workspace rules. It is not repo data.
  - The load answer says to follow the skill for this task, within the agent's own instructions.
  - The node's instructions and the workspace rules win any conflict.
  - A skill cannot change the agent's tools, gates or egress. The engine enforces those whatever the agent reads.
- **Sandbox copy.** Each attempt copies the run's pinned skill versions read-only into the sandbox at `/workspace/skills/<name>/v<version>/`, owned by root like the artifacts. The copy includes scripts, which are not executable and are never run.
- **Events.** An agent's `node_started` carries `skills: [{id, version}]`. Each load or file read emits `skill_loaded` (`skill`, `version`, `path`, `chars`, `cut`, `call_id`), which is added to the web's `EVENT_TYPES` (lessons 21). No event carries skill text.
- **Trifecta.** `skills.load` and `skills.read_file` have manifests with the private leg only: workspace content, written by the team, not untrusted input.
- **Architect.** `architect.list_skills {}` (private leg) returns the workspace's skills at their latest published version: id, version, name, description and tools.
  - It is in `ARCHITECT_TOOLS` and `ARCHITECT_MANIFESTS`, and offered in drafts (`DRAFT_TOOLS`).
  - The instructions say when to attach a skill.
  - `check_ops` validates skills as `POST /runs` does.
- **Copilot.** The SDK's own skill and instruction discovery stays off, as in 15.1. The real run checks this and a test pins it.

### Out of scope

- The Skills page, the side-panel picker and the console's display of a loaded skill: phase 15.6.
- Running a skill's scripts. Agents have no exec tool. Scripts are stored and copied only, until plugin nodes and sandbox isolation (10.1, 10.2).
- Skills that bring their own tools: user tools come in 15.4. A skill can only name platform tools, and only as requirements.
- Drafting a skill from a Markdown file with an agent (15.5). Import here is a direct parse.
- A skill used as a flow step, skills on hubs, reduce agents and classifiers, a "latest" pin, updating callers in bulk, deleting or unpublishing a skill, sharing across workspaces, and binary files.
- Template parameters that bind `skills` (15.2's allow list stays as it is).

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Scope | Backend slice; the UI is a new phase 15.6 | The user's choice. It keeps the PR reviewable. Activity's tool cards already show a `skills.load` call, so the real run can be read without the new screens. |
| How a skill is loaded | An index in the system prompt, plus our own `skills.load` / `skills.read_file` tools | "Loaded when its task matches" (roadmap). It is portable across providers (principle 4, AC-6). Claude's API skills need Anthropic's code-execution container and would not run on Copilot. |
| Trust | A published skill is instructions, below the node's instructions and the workspace rules | A person on the team imports and publishes it, as with workspace rules (15.1). Tools, gates and egress stay engine-enforced (principles 2 and 3). |
| Tools a skill needs | Declared at import; the node must grant them (`skill_tool_not_granted`) | Nothing grants a tool behind the canvas's back, and the trifecta check (13.9) still sees every grant. |
| Pinning | `{id, version}` only; resolved once and stored on the run | "Pinning a newer version changes it again" (roadmap). Resumes tell the same skill (the 6.5 and 8.3 pattern). |
| Drafts | Attachable only while the skill was never published | The same rule as composites (6.6). |
| Scripts | Stored and copied read-only, never run | No exec tool exists. Running scripts needs 10.1 and 10.2's trust controls (the idea's open question). |
| Import format | `SKILL.md` frontmatter and body, plus text files in a JSON body | Agent Skills' format. A JSON body avoids zip handling (path traversal, bombs) in a backend slice. |
| Run storage | Refs per node key on the run; content read from the append-only versions | Versions never change, and nothing deletes them yet. |

## Open questions

- Does an agent call `skills.load` when only the index tells it to (lessons 16)? The first real run decides. If it does not, the index wording changes first. A per-attachment `load: always` (put the body in the prompt) is the fallback and needs the user's agreement.
- Does the Copilot SDK discover skills from the working directory or the user's profile on its own? This is checked on the real run, and turned off if it does.

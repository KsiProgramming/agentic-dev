# Architect tools

Roadmap phase: 9.2
Branch: plan/9.2-architect-tools

## Context

Milestone 9 (Flow Architect) is next up, and 9.1 (RepoProfile builder, #277) is done. The Architect turns "a goal and repo context" into graph operations (mission, "Flow Architect"). Before it can propose anything (9.3's `propose_ops`, 9.4's `POST /architect/drafts`), it must be able to see what it builds with:

- the primitives and their parameters;
- the workspace's composites;
- the repo it works on;
- whether a draft would run.

All four already exist in the platform, for people rather than for a model:

- **Primitives:** `NODE_MANIFESTS` (5.3) feeds the palette and the side panel. Each manifest carries a form-ready JSON Schema that is too large to give a model whole for every kind.
- **Composites:** `list_composites` and `composite_manifest` (6.6) feed the palette's workspace section.
- **Repo profile:** 9.1 stores it per `(workspace, repo, sha, profiler_version)` and reads it through `agentic_store.repo_profiles`.
- **Validation:** `check_workflow` (`agentic_store.policy`) is the one validator under the workspace's policy, with its composites resolved. Graph ops are applied by `apply_graph_ops` (5.1).

This phase wraps them as four read-only tools on a platform-owned `architect` MCP server, so the Architect sees the same building blocks on Claude and Copilot (principle 4). The tools never write. Since `validate` takes graph ops, 9.3's repair loop can check a proposed batch before anything is stored.

There is no Architect agent yet (9.3, 9.4). To meet the "Done when" and lessons rule 1, a **probe** runs one real agent on **GitHub Copilot** with the four tools and a goal, and its transcript is read call by call.

Principles that drive it:

- **1:** the Architect checks ops with the same `apply_graph_ops` and the same validator the canvas uses, never a copy.
- **4:** tools live in the platform as an MCP server.
- **5:** the README excerpt, the profile summary and composite names and descriptions are data.
- **7:** introspection only. Proposing, storing and showing drafts are later phases.

## Scope

### In scope

- **The `architect` MCP server** (`agentic_tools.architect`). It is built per workspace, from the store's session factory and a `workspace_id`, in the pattern of `ProfileReader`. Its four tools:
  - **`architect.list_primitives {kind?}`.** Without `kind`, a compact catalog in palette order. Each entry has:
    - `kind`, `label`, `description`, `category` and `slots`;
    - `params`: name, type, required, enum and a one-line description per parameter.

    The catalog is built from `NODE_MANIFESTS`, so a new primitive appears with no change here. With `kind`, it returns that primitive's full manifest:
    - its parameter JSON Schema and `default`;
    - its grantable `tools`, each with its 13.9 legs.

    An unknown kind gets one fixed text listing the known kinds.
  - **`architect.list_custom_nodes {}`.** The workspace's composites (6.6), each at its latest published version, by name. Each entry has:
    - `workflow_id`, `version`, `label` and `description`;
    - the `input_schema` and `output_schema` of that version;
    - the `subflow` node that calls it (the composite manifest's `default`).

    Plugin nodes are 10.1's.
  - **`architect.get_repo_profile {repo, sha?}`.** The stored 9.1 profile of `repo` in this workspace: the newest one, or the one at `sha`. It returns `sha`, `summary`, `summary_model` and `facts`, as `repo.profile` returns them. With no profile, it answers one fixed text that says no profile exists for that repo or commit. It never builds a profile, since building needs a sandbox (9.1).
  - **`architect.validate {spec, ops?}` or `{workflow_id, base_version?, ops}`.** It returns `{valid, issues}`.
    - **Given a spec:** the spec is validated under the workspace's policy through `check_workflow`, with composites resolved and the Copilot connection gap checked as `POST /workflows/{id}/validate` does.
    - **Given ops:** `apply_graph_ops` applies them to the spec, or to the stored version (the latest when `base_version` is unset), then the result is validated.
    - **An op that cannot apply:** it answers with the op error `{code, message, op_index, node_id}` and no issues.
    - **Size of the answer:** it never echoes the whole spec, only `node_count` and the ids of the nodes the ops added or removed.
    - **What it never does:** store anything or write an audit entry.
- **One shape for every answer.** Each tool returns structured JSON text. A tool's refusals are fixed texts, never an exception's words. Every answer is cut at the `artifacts.read` cap (256 KB) with `truncated`. A test pins the compact catalog's size, with a target under 16 KB.
- **Architect tools are not workflow tools.**
  - They are listed in their own `ARCHITECT_TOOLS` set, and each has a `ToolManifest` with its legs:
    - `get_repo_profile` reads private and untrusted data;
    - `list_custom_nodes` reads private data;
    - the other two have no leg.
  - They are kept out of `PLATFORM_TOOLS`, `AGENT_TOOLS`, `READ_TOOLS` and the palette. A spec that grants `architect.*` is an `unknown_tool` issue.
  - A registry test keeps the server's tools and `ARCHITECT_TOOLS` in sync.
- **Tool descriptions say when to use each tool** (lessons rule 16). Every tool also takes the optional intent `description` (11.8, `strict_tool`).
- **The probe** (`agentic_worker.architect_probe`, run with `uv run python -m agentic_worker.architect_probe`). Given a workspace, a repo, a goal and the provider (Copilot), it:
  - opens the provider's runtime as the worker does, with the person's personal Copilot connection (8.2);
  - sends one `AgentRequest` with Architect instructions, the four tools and the goal as data between tags;
  - writes the event stream to a JSONL file: tool calls, their arguments and answers, and the final text.

  The instructions tell the agent to start with the profile and the catalog, and to check a small draft with `validate` before describing it. The probe is a development tool, not a product surface. It writes no run, no event to `run_events` and no audit entry.
- **Specs:**
  - tech-stack: a new "Architect tools (API contract)" section, a line in the Tool layer and decisions log rows;
  - roadmap: the 9.2 row links this plan;
  - a `CHANGELOG.md` entry;
  - a lessons entry if the real run shows something the tests missed.

### Out of scope

- `propose_ops`, structured output and the repair loop: 9.3. `validate` is the check it will call.
- `POST /architect/drafts`, rationale per node, Assisted mode: 9.4.
- Chat docked to the canvas, op diffs: 9.5.
- `estimate`, `search_templates`, `search_runs`: 9.6.
- Plugin nodes in `list_custom_nodes`: 10.1.
- A REST catalog endpoint or any web change. The palette keeps reading `GET /node-types`.
- Building a profile on demand from the Architect. It reads only what 9.1 stored.
- Showing the probe in the run console. There is no run until 9.4.
- Skills discovery (a `list_skills` tool, `ideas.md`).

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the tools live | A platform-owned `architect` MCP server in `agentic_tools`, built per workspace | Principle 4: the same tools on Claude and on Copilot (custom tools, 8.2). `agentic_tools` already depends on the store and the engine. A server per workspace means a tool never takes a workspace argument a model could change. |
| `validate` takes ops | `{spec, ops?}` or `{workflow_id, base_version?, ops}`, through `apply_graph_ops`, then `check_workflow` | The user's choice. 9.3's repair loop needs to know whether a batch of ops applies and validates before anything is stored. One applier and one validator (principle 1; tech-stack "Validation" row) mean the Architect never disagrees with the canvas or `POST /runs`. |
| What `validate` returns | `{valid, issues}`, or the op error; `node_count` and the added and removed ids, never the full spec | A model does not need its own spec read back. Keeping the answer small keeps the Architect inside the 60 s first-draft budget. |
| Catalog size | Compact list by default, one kind in full on request | The full form-ready schemas of every kind are too large to send on each call. The model asks for detail only for the kinds it uses. |
| Not workflow tools | `ARCHITECT_TOOLS`, outside `PLATFORM_TOOLS`, each with a `ToolManifest` | A workflow agent must never introspect or validate workflows (no self-modifying flows). The legs keep the trifecta model complete for when the Architect becomes a node or a service (9.4). |
| Profile lookup | By `repo` (and optional `sha`) inside the server's workspace; never built on demand | A private repo's profile never leaves its workspace (9.1). Building needs a sandbox and costs a model call, which is not the Architect's job. |
| Real run | A probe on Copilot, read from its JSONL transcript | The user's choice (Copilot, as in 9.1). There is no run to read in the console before 9.4, so the transcript stands in for the Activity tab. That departure from lessons rule 1's wording is recorded in the PR. |

## Open questions

- **The probe's model on Copilot.** It uses the workspace's `copilot_model`, else `COPILOT_MODEL` (`auto`). Whether to pin an Opus-class model for the Architect (tech-stack: "Opus for … the Flow Architect") is settled in the real run and recorded.
- **Copilot custom tools and union schemas.** Whether Copilot accepts a tool whose arguments are a union (`spec` or `workflow_id`) is checked first in task group 3. If it does not, `validate` takes one flat object with all fields optional and a fixed refusal when the combination is wrong.

# MCP resources and prompts in flows

Roadmap phase: 15.9
Branch: plan/15.9-mcp-resources-prompts

## Context

The explorer (15.8) lets a person read an MCP server's resources and render its prompts, but runs can use neither. This phase gives an agent node two things: **resources** it may read while it works, and **instructions taken from a published copy of a server's prompt**. It is the last phase of Milestone 15.

It builds on:
- the guarded client, `McpSession` and fixed error codes (15.4), and the explorer's reading and rendering code (15.8);
- the skills pattern (15.3, 15.6): versions that never change, pins resolved once per run, a tool scoped to its node, a picker, and Activity;
- published template parameters (15.2) and the trifecta check (13.9);
- principle 5 (server content is data), principle 4 (the same on Claude and Copilot) and principle 6 (every read is visible).

**User's choices.** The whole roadmap row, with its screens. Prompts are captured with markers and reviewed by a person. Besides the stub tests and a real Copilot run: a hostile resource case, a browser test with screenshots, and a run against a third-party server.

**What reading the code showed.**
- An MCP server returns a prompt already filled in, never as a template. Keeping its arguments open needs a capture step.
- The SDK's `UriTemplate.match` accepts a URI with extra query parameters, and a `{name}` value holding an encoded `/`. Matching alone would let an agent read more than its grant.
- `AgentNode.instructions` is required today, and the run record and "Ask a run why" read it directly.
- A connection's URL, kind and auth never change after creation, so a run needs only the connection's id to be reproducible. Its secret can be replaced.

## Scope

### In scope: resources

- **Grant.** An agent node takes `resources`, at most 8 entries of `{connection, uri | uri_template, description?}`. `description` is written by the workflow's author. The picker shows the server's own description, but never copies it into the grant. Orchestrator workers are agent nodes, so they take grants too.
- **Reading.** The engine adds one tool to such a node, `resources.read {connection, uri}`. The agent is told its grants in a "# Resources" section of its prompt, which says when to use the tool (lessons 16). Content is read live during the run.
- **What a grant allows.** Only that node's grants, checked by the tool and not by the agent:
  - a `uri` grant matches exactly;
  - a `uri_template` grant matches when the URI fits the template, no value holds `..`, and a single-segment value holds no `/`. The server is sent the URI rebuilt from the template and the matched values, so extra query parameters never reach it.
- **Answer.** Text between `<resource>` tags, framed as data that cannot change the task. It is capped at 256 KB and says when it was cut; a resource over 1 MB, the client's response cap, is refused with `response_too_large`. A binary resource answers with its type and size only.
- **Failures** are fixed codes: 15.4's call codes and `mcp_error`, plus `resource_not_granted` and `resource_binary`. The agent sees the code and goes on.
- **Trifecta (13.9).** `resources.read` holds the private and untrusted legs, and counts for every node with a grant.
- **Event** `resource_read`: connection, URI, grant, outcome code, size, `ms`, cut and call id, never content. `node_started` lists the node's grants.
- **Side panel.** A "Resources" field on the agent: pick an MCP connection, choose from its listed resources and templates, or type a URI. Typing still works when the server does not answer.
- **Activity.** "Read docs://guide from team-docs", with "(cut)" or the failure's reason.

### In scope: prompts

- **Registry.** A workspace holds prompts in versions that never change, draft then published, as skills are. A version holds the text, its arguments (name, description, required) and its source: connection, prompt name on the server, and when it was captured.
- **Capture.** From the explorer's Prompts tab, "Publish as team prompt":
  1. The platform renders the prompt once with a unique marker as each argument's value, and turns each marker found into a `{{argument}}` slot.
  2. It reports, per argument, whether a slot was placed, was not found, or the server refused the marker. For a refusal the person gives sample values and places the slot by hand.
  3. The person reads and edits the text, saves it as a draft, then publishes it.
- **Text.** Messages are joined in order, with the role named when it is not `user`. Embedded text resources are copied in, so they are frozen too. Images, audio and links are left out and listed. Text with hidden characters or HTML comments is refused with `hidden_text`, the rule 15.5 applies.
- **Use.** An agent node takes `instructions_from: {prompt, version, arguments}` instead of `instructions`; exactly one of the two is set. The engine fills the slots in one pass, so a slot inside a value is not filled again. The result is the node's instructions, and everything the engine adds after them stays the same.
- **Arguments** are text set by the workflow's author, or by a template's parameters (15.2: `instructions_from.arguments.*` becomes bindable). They never come from an earlier step's output.
- **Never live.** Neither saving a workflow nor running one calls the server for a prompt. A server change reaches a flow only through a new published version that the workflow is moved to.
- **Screens.** A "Prompts" tab on `/tools`, and `/tools/prompts/[id]` with versions, contents, Compare, Used by, "Capture again" and Publish. In the side panel, the instructions switch between "Written here" and "Team prompt", with version, arguments, a preview of the final text, and "vN pinned · vM available".
- **Activity** names the prompt and version a node used.

### In scope: both

- Validation in `POST /runs`, save, the canvas and the Architect's checks: `unknown_tool_connection`, `connection_not_mcp`, `resource_uri_invalid`, `duplicate_resource`, `unknown_prompt`, `prompt_unpublished`, `prompt_argument_missing` and `prompt_argument_unknown`. Called workflows are checked too. A connection with a missing secret stays `409 tool_connection_not_usable`.
- The run's current spec decides grants and prompts: a resume and a rerun from a step follow it, the rerun sheet can edit it, and an adaptation can revoke a grant. `runs.mcp_resources` and `runs.prompts` record what the run started with.
- Audit for prompts: `prompt.captured`, `.created`, `.versioned` and `.published`, with ids, sizes and codes, never text.

### Out of scope

- Resource subscriptions, binary content given to agents, and a tool that lists a server's resources to an agent.
- Resources or prompts on hubs, reduce agents, classifiers and independent reviewers (13.6), as for skills or by the reviewer's design.
- A `tool` node that reads a resource, and arguments bound to an earlier step's output.
- Writing a team prompt from scratch, or editing a workflow's prompt text inside the node.
- The Architect proposing resources or prompts. It keeps the ones a workflow already has.
- stdio servers (10.1), and deleting or unpublishing a prompt.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Phase size | Both halves with their screens, in one phase | User's choice. The plan orders resources before prompts, so each half can be reviewed on its own. |
| Freezing arguments | Capture with markers, then a person's review | User's choice. The only way to keep arguments open with no live call at run time. |
| Text that depends on an argument's value | Not captured; the screen says so | One rendering shows one branch. The person can edit the text, or publish a second prompt. |
| Matching a template | Match, check the values, rebuild the URI and send that | Otherwise the agent, steered by hostile content, could widen its own grant (principle 2). |
| Tool name | `resources.read` | Claude reserves `mcp__`, which `mcp.read_resource` would be sent as. |
| Attachable prompt versions | Published only | Stricter than skills: a prompt replaces the whole instructions, so a draft is never run. |
| Resource legs | Always private and untrusted | The row asks for untrusted. A declared "not private" would be a promise about content that changes on the server; repo reads are treated the same way. |
| Resource content | Live, not frozen | It is data, like a repo file or a Jira issue. Only instructions need freezing. |
| Published prompt | Ranks as the node's own instructions | A person on the team reviewed and published it, as with a skill (15.3). It cannot add tools or remove gates. |
| Prompt storage | Its own tables, not a skill | A skill is loaded when its task matches; a prompt is the instructions and has arguments. |
| Where prompts live in the UI | A tab on Tools | They come from the same connections. A new sidebar section for one list is not worth it. |
| Provider parity | Our own tool and our own prompt text on both providers | Principle 4. Neither provider's native MCP support is used. |

## Open questions

None. Settled while building (see `findings.md`):

- `mcp__` is a reserved prefix for tool names on Claude, so the tool is `resources.read` (sent to Claude as `resources__read`), not `mcp.read_resource`.
- The third-party server is `https://mcp.svelte.dev/mcp` (no auth; many resources).

# User-authored tools

Roadmap phase: 15.4
Branch: plan/15.4-user-authored-tools

## Context

The roadmap's "Next up" line names Milestones 9 and 14. Both are done, and 15.1 to 15.3 are planned and done, so this is the first unplanned phase in file order. The "Next up" line is stale again and needs its own small PR.

Today a team's own services (an ownership lookup, a release-notes store, an internal API) cannot be called by its agents. The only tools are the platform's own (principle 4: "Tools live in the platform"). This phase lets a team register a tool that it hosts, version it and publish it. It can then be granted to an agent or drawn as a `tool` node, under the same rules as the platform's tools:
- credentials stay out of agents' reach (tech-stack, Tool layer);
- writes go behind a gate with a plan (principle 3, 13.8);
- every tool declares its trifecta legs (13.9);
- the response is data, never instructions (principle 5).

It builds on:
- draft → published versions (6.6);
- pinned refs resolved once per run (6.5, 15.3);
- encrypted workspace secrets (1.4);
- write plans and the batch check (13.8);
- the trifecta check (13.9);
- `McpToolExecutor` and the `mcp` SDK already in the tree (`mcp` 2.3.0, whose `streamable_http_client` accepts our own `httpx2.AsyncClient`).

It unblocks:
- the screens, a new phase **15.7 "Tools in the UI"**;
- tool drafts from Markdown (15.5, "a README becomes a tool draft");
- skills that require a team's tools;
- 19.7's "a team's own checker plugs in as a user tool".

**User's choices.**
- A backend slice that covers both HTTP and remote MCP endpoints. The form, the Test button and the side-panel picker move to 15.7, which is added to `roadmap.md` on this branch.
- Calls are made by the worker (and by the API for a test) through one guarded client.
- A write's plan is built by the platform from the request, not by the endpoint.

## Scope

### In scope

- **Tool connections.** A tool connection is an endpoint the team hosts, with its credential. Several tools can share one, so a team's MCP server with five tools has one credential.
  - Fields: `connection_id` (slug), `name`, `kind` (`http` | `mcp`), `base_url`, `auth` (`none`, `bearer`, or `header` with a header name).
  - The secret is encrypted under the workspace's data key, like every other secret (`agentic_secrets.envelope`), with a `key_hint`.
  - `base_url` cannot be changed after creation, so a published version never starts calling another host. Moving to another host means a new connection. The secret can be replaced at any time; doing so does not create a new tool version.
  - The secret is never returned, logged or audited.
- **Tools and versions.** A tool is `custom.<tool_id>` (`tool_id`: `^[a-z][a-z0-9_]{0,47}$`), owned by the workspace. Each version is immutable (append-only, enforced by a trigger, as `skill_versions`) and holds:
  - `connection_id`;
  - for `http`, a `path` under `base_url`; for `mcp`, the `remote_tool` name on the server;
  - `description` (at most 1,024 characters);
  - `input_schema` and an optional `output_schema` (the 4.2 port rules: an object at the root, local `$ref`s only, 16 KB);
  - `writes` (bool);
  - the trifecta legs `reads_private`, `reads_untrusted` and `sends_out`, all three required with no defaults. `writes: true` requires `sends_out: true`;
  - `timeout_s` (default 10, at most 60).
  - Publishing is recorded in an append-only publications table, as in 6.6. Once a tool has a published version, its drafts cannot be pinned. A tool that was never published can be pinned at any version.
  - There is no delete or unpublish.
- **MCP specifics.** When a version is created, the API connects to the server, reads `tools/list` and finds `remote_tool`.
  - The version stores the listed input schema, the listed output schema (if any) and the annotations. The author may override the description.
  - At call time, the first call of a run checks that the server still lists the tool with the same input schema hash. If not, the call fails `tool_changed`.
  - Annotations such as `readOnlyHint` are stored and returned, but `writes` is the author's decision. The API answers `warnings` when an MCP tool is marked `writes: false` and the server does not say it is read-only.
- **API.** All routes take `?workspace_id=`, and another workspace's tool or connection is `404`.
  - Connections: `POST /tool-connections`, `PUT /tool-connections/{id}/secret`, `GET /tool-connections`.
  - Tools: `POST /tools`, `POST /tools/{id}/versions`, `POST /tools/{id}/publish {version}`, `GET /tools`, `GET /tools/{id}?version=`, `GET /tools/{id}/versions`.
  - Test: `POST /tools/{id}/versions/{v}/test {arguments, write?}` calls the endpoint for real and returns the status, the duration, the output after redaction and the schema checks. Testing a writing tool needs `write: true`.
  - Audit: `tool_connection.created`, `tool_connection.secret_set`, `tool.created`, `tool.versioned`, `tool.published` and `tool.tested` carry ids, versions, hosts and sizes, never arguments, outputs or secrets.
- **Pinning in a spec.** `WorkflowSpec.custom_tools: [{id, version}]` pins each tool once per workflow, with at most 16 pins and unique ids. Nodes name the tool `custom.<id>`:
  - in an agent's `tools`, for tools that do not write;
  - as a tool node's `tool`, for any tool, with `args`, or with `args_from` (a JSON run artifact written before the node, the 6.7 pattern).
  - Subflows and composites keep their own pins.
- **Validation.** The workspace's tools are loaded before validation runs, as for skills. New issues:
  - `custom_tool_unpinned`: a node names `custom.x` and the workflow does not pin it;
  - `unknown_custom_tool`;
  - `custom_tool_unpublished`;
  - `custom_write_not_tool_node`;
  - `custom_write_without_gate`;
  - `not_allowed_in_*` for a write inside a loop, map, parallel or orchestrator worker (the 7.2 rule: it would repeat after one approval);
  - `invalid_args`: static `args` that do not match the input schema.
  - The trifecta check counts each tool's declared legs.
  - `POST /runs` answers `409 tool_connection_not_usable` when a pinned tool's connection needs a secret it does not have.
- **Resolved once per run.** `create_run` stores `runs.custom_tools`: for each node id, the `custom.<id>` names mapped to their versions, plus a snapshot of each version used (endpoint, schemas, legs). Resumes and a rerun from a step reuse it.
- **The guarded call (`agentic_tools.custom`).** One client is used by the worker's executor and the API's test. It:
  - requires HTTPS; plain `http` is allowed only to hosts inside the allowed networks;
  - resolves DNS once and pins the connection to that address, with SNI and `Host` kept;
  - refuses loopback, link-local, private, CGNAT, unspecified, multicast and reserved addresses unless the deployment lists their CIDR in `USER_TOOLS_ALLOWED_NETWORKS`;
  - never allows the cloud metadata addresses;
  - never follows a redirect;
  - connects within 5 s and ends at the tool's `timeout_s`;
  - sends at most 256 KB and reads at most 1 MB.
- **What a call sends and returns.**
  - An HTTP call is `POST <base_url><path>` with the arguments as a JSON body and the credential header. Other headers: `Agentic-Run`, `Agentic-Node`, `Agentic-Tool: custom.<id>@<version>`, and for a write an `Idempotency-Key` (run, node and call), so a step run again after a crash can be deduplicated by the endpoint.
  - An MCP call is `tools/call` over streamable HTTP through the same guarded client.
  - Arguments are checked against the input schema before the call (`input_invalid`, nothing sent).
  - A JSON answer that matches `output_schema` becomes the result's `data`. A mismatch is `output_invalid`.
  - Errors are fixed codes: `http_<status>`, with up to 2,000 redacted characters of a 4xx body; `timeout`, `redirect_refused`, `address_refused`, `tls_error`, `response_too_large`, `tool_changed`, `connection_not_usable`.
  - The output passes `agentic_secrets.redact` with the connection's own secret registered, so an endpoint that echoes its token cannot put it in an event.
- **Writes.** A writing tool is an outward write (it joins `PLANNED_WRITE_TOOLS` through a dynamic check) and has a platform-built plan:
  - action `call_tool`;
  - summary "Call `custom.<id>` v<N>: POST https://host/path" (MCP: the server's host and remote tool);
  - `body`: the arguments as pretty JSON;
  - `fields`: `tool`, `version`, `url`, `method` and `arguments_sha256`;
  - `expect`: `{version, url}`.
  - The batch check re-plans as for every other write. `compare` checks the request actually sent (url, method and arguments hash).
  - `args_from` is resolved at the plan step, so the gate shows the exact payload.
- **Agents.** A user tool reaches an agent as a tool definition with its description and input schema, on Claude and on Copilot alike (Copilot through the existing custom-tool registration). It also takes the optional intent `description` (11.8).
- **Events.** One new event, `custom_tool_request`, carries `tool`, `version`, `connection`, `kind`, `method`, `host`, `path`, `status`, `ms`, `bytes_out`, `bytes_in` and `call_id`, and no arguments, body or headers. It is added to `EVENT_TYPES` (lessons 21). The existing `tool_call` and `tool_result` events show what the agent sent and got, after redaction.
- **Node manifests.** `GET /node-types?workspace_id=` adds the workspace's published tools at their latest published version. Their manifests (legs, `writes`) go into the agent's `tools` list (non-writing only) and the tool node's list. Without `workspace_id` the answer does not change.
- **Architect.** `architect.list_tools {}` (private leg) returns published tools: id, version, description, `writes` and legs. The Architect's instructions say how to pin and grant one, and that a writing tool needs a tool node after a gate. `check_ops` validates pins as `POST /runs` does.

### Out of scope

- The screens: the Tools page with the definition form, Test from the form, versions and publish, the connection card, and the tool picker in the side panel. They are phase 15.7, "Tools in the UI".
- Drafting a tool from a README (15.5).
- Implementations that run in a container (plugin nodes, 10.1).
- Request methods other than `POST`, query or path templating, and OAuth flows for a tool's credential.
- Skills that require a user tool (`tools` on a skill stays `AGENT_TOOLS`); a later phase once 15.7 lands.
- Deleting or unpublishing, sharing across workspaces, "latest" pins, and an egress proxy for tool calls (10.2's production isolation may move calls behind one).
- Per-workspace host allowlists: the allowed networks are per deployment.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Breadth | Backend for HTTP and remote MCP; screens in a new 15.7 | User's choice. The 15.3 / 15.6 split keeps the PR reviewable; "Done when" needs no screen. |
| Credential model | A tool connection (endpoint and secret) that tools reference; `base_url` immutable | "Stored like a connection" (roadmap). One secret for an MCP server's many tools. A published version cannot be moved to another host by editing a connection. |
| Who calls | The worker (and the API for a test), through one guarded `httpx2` client pinned to the resolved IP | User's choice. Blocks SSRF to Postgres, Redis and cloud metadata. Private networks only when the deployment allows them, since self-hosted tools often live on one. |
| Plans for writes | Built by the platform from the request; the result check compares what was sent | User's choice. Every write needs a plan (13.8); an endpoint's own dry run could lie and would burden every team. |
| Pins | `custom_tools` once per workflow, names `custom.<id>` in nodes | One version per flow keeps an agent and a tool node on the same tool (the "Done when"). Tool names stay plain strings for every existing check. |
| Legs | Declared by the author, all three required; a write must send out | 13.9: every tool declares its legs. The platform cannot know what a team's service reads. |
| MCP schema drift | Schema frozen in the version; a run's first call checks the server's listing | Versions never change (6.6). A server that changed its tool is refused, not silently called. |
| Idempotency | `Idempotency-Key` on every write call | A step retried after a crash must not write twice. We cannot look the write up as `jira.comment` does. |

## Open questions

- Whether Copilot's per-custom-tool permission request (lessons 10) asks once for each `custom.*` tool. The real run checks this.

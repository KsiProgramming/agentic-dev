# Plan: User-authored tools

The order follows the user's choice: models, tables and API first, then the guarded caller, then the engine (grants, legs, gates, plans), then the Architect, the docs and the real run. There is no UI work beyond the generated client and `EVENT_TYPES`, because the screens are 15.7. Each group leaves `main` working.

## 1. Contract and spec models

- [x] `specs/tech-stack.md`:
  - a "User tools (15.4, API contract)" section: connections, versions, the guard, call shape, errors, pins, validation issues, plans, events, manifests and the Architect;
  - lines under Tool layer and Security & secrets (`USER_TOOLS_ALLOWED_NETWORKS`);
  - remove "legs for user tools (15.4)" from Node manifests' "Not yet";
  - decisions-log rows from `requirements.md`.
- [x] `specs/roadmap.md`: 15.4's row gets its "Plan:" link. Check the 15.7 row added on the planning branch.
- [x] `CHANGELOG.md` entry under `## [Unreleased]`.
- [x] `agentic_runtime.custom_tools` (pure, shared by store, API, engine and tools):
  - `ToolConnection`, `CustomToolVersion` and `CustomToolRef {id, version}`;
  - the id pattern and `custom.` prefix helpers;
  - the caps (description, timeout, 256 KB out, 1 MB in);
  - the fixed error codes;
  - the leg rule: `writes` requires `sends_out`.
- [x] `agentic_engine.spec.models`:
  - `WorkflowSpec.custom_tools: list[CustomToolRef]` (at most 16, unique ids);
  - `ToolNode.args_from`, allowed only on `custom.*`;
  - `custom.*` names accepted in `tools` and `tool` without widening `PLATFORM_TOOLS`.
- [x] `scripts/export_workflow_schema.py`: regenerate the JSON Schema, `node-types.json` and the architect fixtures. The stale-fixture tests must pass.

## 2. Store and migration

- [x] Alembic `0063_user_tools` creates:
  - `tool_connections` (workspace, `connection_id`, `name`, `kind`, `base_url`, `auth`, `header_name`, the encrypted secret columns as `connections` has them, `key_hint`, `created_at`);
  - `custom_tools` (workspace, `tool_id`, `latest_version`);
  - `custom_tool_versions`, append-only through a trigger as in `0062`: connection, `path` or `remote_tool`, `description`, schemas, `annotations`, `writes`, legs, `timeout_s`, `input_schema_sha256`;
  - `custom_tool_publications` (append-only);
  - `runs.custom_tools` (JSONB, nullable).
- [x] `agentic_store.custom_tools`:
  - `create_connection`, `set_secret`, `list_connections`;
  - `create_tool`, `add_version`, `publish_version`, `list_tools`, `get_tool`, `list_versions`;
  - `load_custom_tools(refs)`, the catalogue validation needs;
  - `latest_published(workspace)`;
  - `connection_secret(workspace, id)`, for the worker and the API test only.
  - Every call takes the workspace.

## 3. The guarded client (`agentic_tools.custom`)

- [x] `net.py`:
  - resolve the host and check every address against the refused ranges and `USER_TOOLS_ALLOWED_NETWORKS`; metadata addresses are refused always;
  - an `httpx2` transport that connects to the pinned IP with SNI and `Host` kept;
  - no redirects, a 5 s connect timeout and the tool's total timeout;
  - streamed reads cut at 1 MB.
- [x] `http.py`: the `POST` with the JSON body, credential header, `Agentic-*` headers and `Idempotency-Key` on writes. It maps answers and failures to the fixed codes and keeps 2,000 redacted characters of a 4xx body.
- [x] `mcp.py`:
  - `streamable_http_client(http_client=<guarded client>)`;
  - list tools at create time and on a run's first call (schema hash check, `tool_changed`);
  - `call_tool`; `structuredContent` becomes `data`.
- [x] The secret is registered with `agentic_secrets.redact.registered` for the call, and the output is redacted before it is returned.
- [x] Unit tests against a local stub server (HTTP and an MCP `FastMCP` app):
  - every refused address, including a DNS answer that mixes a public and a private address;
  - a redirect, a timeout and an oversize answer;
  - an endpoint that echoes its token;
  - schema checks in both directions.

## 4. API

- [x] `agentic_api.custom_tools` router: the connection and tool routes in `requirements.md`, `404` across workspaces, the audit entries, and MCP listing at version create (`remote_tool_not_listed`, `warnings`).
- [x] `POST /tools/{id}/versions/{v}/test` through the guarded client. A writing tool needs `write: true` (`422 write_not_confirmed`).
- [x] Check that `api` may depend on `agentic_tools` for the client; if it may not, move `net.py` into a package both already use.
- [x] Regenerate the OpenAPI client for `web/` (no screens).

## 5. Engine and worker

- [x] Validation (`custom_tool_issues`, given the catalogue as with `load_subflows`):
  - the issues in `requirements.md`;
  - `args` checked against the pinned input schema;
  - `args_from` must name a JSON artifact written before the node (`artifact_unknown`);
  - writes reuse the gate-scope and container rules of `jira_write_issues`.
- [x] Trifecta (`trifecta_issues`) reads each `custom.*` tool's declared legs from the catalogue.
- [x] `create_run`:
  - resolve pins per node (subflows and composites included) into `runs.custom_tools`;
  - refuse with `409 tool_connection_not_usable`.
- [x] Worker: a `CustomToolExecutor` added to `RunTools` only when the run pins tools.
  - It routes by `node_id` to the node's pinned version and opens one MCP session per connection, lazily.
  - It writes `custom_tool_request` events.
  - Add `custom_tool_request` to `events.py` and `EVENT_TYPES` in the same PR (lessons 21).
- [x] Writes:
  - the dynamic outward-write check so `planned_writes` includes `custom.*` writes;
  - plan mode in the executor (`plan: true` builds the `call_tool` plan with nothing sent);
  - `fill_for` and `compare` for `call_tool`;
  - `args_from` resolved in the plan step and the write step alike.
- [x] Node manifests: `GET /node-types?workspace_id=` adds published tools, with legs and `writes`, to the agent and tool node `tools` lists.
- [x] Engine tests for what agents receive:
  - the agent's request lists `custom.<id>` with its description and schema;
  - a tool node's result `data`;
  - the node id on the call;
  - a resume reuses the pinned version after a newer one is published.

## 6. Architect

- [x] `architect.list_tools {}` in `ARCHITECT_TOOLS`, `ARCHITECT_MANIFESTS` and `DRAFT_TOOLS`, with the private leg.
- [x] Instructions say how to pin and grant a tool, and that a writing tool needs a tool node after a gate.
- [x] `check_ops` validates pins; add a fixture `list-tools.json`.

## 7. Docs, real run, lessons

- [x] `docs/integrations/`: a "Team tools" page covering the endpoint contract (body, headers, idempotency, errors, MCP), `USER_TOOLS_ALLOWED_NETWORKS` and the legs. Add a line to `docs/security/security-model.md` on the guard.
- [x] `scripts/dev/team_tool_stub.py`: a local service for the real run with:
  - a read endpoint (`lookup_owner {path}`);
  - a write endpoint (`post_release_note {title, body}`), which records what it received and its `Idempotency-Key`;
  - the same two tools as an MCP server;
  - a bearer token.
- [x] Real Copilot run on a real repo, with a flow that pins both HTTP tools and one MCP tool:
  - an agent with repo reads and `custom.lookup_owner` writes `notes.json`;
  - a gate;
  - a tool node `custom.post_release_note` with `args_from: notes.json`.
  - Read it step by step in the console, and grep the run's events, audit rows and worker logs for the token.
  - Write the results down in `findings.md` in this folder.
- [x] (no entry: the run showed nothing the tests missed) `specs/lessons.md`: add an entry if the run shows something the tests did not.

## Changes from the plan (recorded during the build)

- Pins are resolved per tool name for the whole run (`runs.custom_tools = {pins, versions}`), with called workflows' pins merged, not per node id; a clash is the new issue `custom_tool_conflict`.
- A write's `ToolOutput.data` carries the request record (`tool`, `version`, `url`, `method`, `arguments_sha256`, `status`, `response`); a tool node's `output_schema` on a write applies to that wrapper.
- `custom_tools` is a document parameter of `setParam` (no `node_id`), so the Architect can pin.
- MCP calls send `Agentic-Run` only (no `Idempotency-Key`): a retried MCP write is not deduplicated by the service. Documented in tech-stack and the security model.

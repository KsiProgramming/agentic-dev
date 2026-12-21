# Validation: User-authored tools

## Done when (from roadmap)

> A team's HTTP tool is published, called by an agent and as a `tool` node in the same flow, and its credentials appear in no event

## Automated checks

### Store (Testcontainers Postgres)
- [ ] Tool versions and publications are append-only: `UPDATE` and `DELETE` are refused by the trigger.
- [ ] A connection's secret is stored encrypted, and its `base_url` cannot be updated.
- [ ] Every store call is scoped to the workspace: another workspace's tool or connection is not found.

### Guarded client (`agentic_tools.custom`, against local stub servers)
- [ ] Refused with `address_refused`: loopback, link-local, private, CGNAT, unspecified and multicast addresses; a host whose DNS answer mixes a public and a private address; and the metadata addresses even when `USER_TOOLS_ALLOWED_NETWORKS` covers them.
- [ ] A private CIDR listed in `USER_TOOLS_ALLOWED_NETWORKS` is allowed. Plain `http` is refused outside it.
- [ ] The connection goes to the pinned IP: a second, different DNS answer is not used.
- [ ] Each failure gives its fixed code: `redirect_refused` for a 3xx, `timeout` at `timeout_s`, `response_too_large` above 1 MB, and `input_invalid` with nothing sent.
- [ ] `output_invalid` when the answer does not match `output_schema`, and `data` set when it does.
- [ ] A 4xx keeps at most 2,000 redacted characters of the body; a 5xx gives its code only.
- [ ] An endpoint that echoes its bearer token in the body and in an error: the token appears in neither the returned output nor the logs.
- [ ] MCP: the tool is listed at create time; `remote_tool_not_listed` when it is not there; `tool_changed` when the server's input schema hash differs on a run's first call; `structuredContent` becomes `data`.
- [ ] Every write call carries an `Idempotency-Key` and the `Agentic-*` headers.

### API
- [ ] Create, version, publish, list and get for tools and connections. `404` across workspaces.
- [ ] Refusals: `422` for a bad id, schema or legs (`writes` without `sends_out`); `409 already_published`.
- [ ] The secret is never in any response.
- [ ] The test route calls the stub and returns its status and redacted output. A writing tool without `write: true` is `422 write_not_confirmed`.
- [ ] The audit entries hold ids, versions, hosts and sizes only. A test searches them for the secret and the arguments.

### Engine and validation
- [ ] Each new issue is raised on the right path: `custom_tool_unpinned`, `unknown_custom_tool`, `custom_tool_unpublished`, `custom_write_not_tool_node`, `custom_write_without_gate`, `not_allowed_in_loop` / `map` / `parallel` for a write, `invalid_args`, and `artifact_unknown` for `args_from`.
- [ ] Trifecta: a flow whose agent reads the repo and is granted a user tool declared `sends_out` is `lethal_trifecta`, naming the tool. It passes with a tool declared without `sends_out`.
- [ ] `POST /runs` answers `409 tool_connection_not_usable` for a pinned tool whose connection lacks its secret.
- [ ] What agents receive (lessons 1):
  - the agent's `AgentRequest.tools` holds `custom.<id>` with the pinned version's description and input schema;
  - its call goes out with the agent's node id;
  - a tool node's result `data` matches the output schema;
  - a resume after publishing v2 still calls v1.
- [ ] Writes (13.8):
  - the gate's `plans` holds a `call_tool` plan with the payload resolved from `args_from`, and nothing is sent to the stub before approval;
  - `write_checked` reads `as_planned`;
  - a changed `args_from` artifact makes the batch check `plan_stale`.
- [ ] `custom_tool_request` is in `events.py` and `EVENT_TYPES` (`event-types.test.ts`). Its payload has no arguments, body or headers.
- [ ] A whole run on the fake runtime with an HTTP and an MCP tool: a sweep of every `run_events` payload, audit row and captured log line finds no secret.
- [ ] `GET /node-types?workspace_id=` lists published tools with their legs, and the answer without `workspace_id` is unchanged (`node-types.json` stale check).
- [ ] Architect: `architect.list_tools` returns published tools only; `check_ops` raises the pin issues (`list-tools.json` fixture).

### Repo checks
- [ ] `uv run ruff check`, `ruff format --check` and `pyright` are clean for the touched packages.
- [ ] The workflow schema and fixtures are regenerated, and the stale tests pass.
- [ ] `cd web && pnpm lint && pnpm typecheck && pnpm test` pass (generated client and `EVENT_TYPES` only).

## Manual / demo checks

- [ ] The real run, on Copilot (never Claude), on a real repo, with `scripts/dev/team_tool_stub.py` running and its network in `USER_TOOLS_ALLOWED_NETWORKS`:
  1. Create a connection with a bearer token. Create `lookup_owner` (HTTP, read), `post_release_note` (HTTP, write) and the MCP `lookup_owner`. Test each through the API, then publish them.
  2. Run the flow: an agent with repo reads and `custom.lookup_owner` writes `notes.json`; then a gate; then a tool node `custom.post_release_note` with `args_from: notes.json`.
  3. In the console's Activity tab, check that:
     - the agent called the user tool with an intent;
     - its result is shown;
     - the gate shows the `call_tool` plan with the payload;
     - after approval the stub received exactly that payload once, with an `Idempotency-Key`;
     - `write_checked` reads `as_planned`.
  4. Search the run's events (`GET /runs/{id}/events`), the audit log and the worker and API logs for the token. Nothing is found.
  5. Note whether Copilot asked for permission once per `custom.*` tool.
- [ ] Write the results down in `findings.md` in this folder, and add a `specs/lessons.md` entry if the run showed something the tests did not.

## Merge criteria

- [ ] All automated checks above pass in CI.
- [ ] The real Copilot run is read step by step and recorded in `findings.md`.
- [ ] `tech-stack.md` has the "User tools (15.4, API contract)" section and its decisions-log rows, `roadmap.md` has 15.4's plan link and the 15.7 row, and `CHANGELOG.md` has an entry.
- [ ] Docs: a "Team tools" integration page and the security-model line on the guard.
- [ ] No secret in any event, audit row or log line (the sweep test and the manual search).
- [ ] New directories are seen by git (`git status`; lessons 12). The change is checked on a clean clone.

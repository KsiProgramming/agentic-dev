# Findings: the real run of 15.4 (2026-12-21)

## Setup
- A clone of the dev database (upgraded 0060 to 0063 by the branch's own migration), with the branch's API and worker as one-off containers (`SANDBOX_BACKEND=fake`, `AGENTIC_JIRA=fake`, Redis db 5, `USER_TOOLS_ALLOWED_NETWORKS` only on those containers). The dev stack's config, database and sandboxes were not touched. Both containers and the clone were removed afterwards.
- `scripts/dev/team_tool_stub.py` ran on the host (HTTP and MCP, bearer token). The worker container reached it at the Docker Desktop host address over plain http, inside the allowed range.
- Provider: GitHub Copilot (`provider: copilot`, the workspace's personal Copilot connection). Repo: `KsiProgramming/WalletSystem`. No Claude run.
- Tools registered through the API:
  - connections `team-http` and `team-mcp` (bearer);
  - tools `lookup_owner` (HTTP read), `lookup_owner_mcp` (MCP read, definition read from the server) and `post_release_note` (HTTP write).
  - Each was tested from the API (`/tools/{id}/versions/1/test`: ok) and published.

## The flow
An agent `analyst` (tools `custom.lookup_owner` and `custom.lookup_owner_mcp`, writes `notes.json`), a gate, then a `tool` node `custom.post_release_note` with `args_from: notes.json`.

## What the console showed, step by step (the run's events)
1. `node_started analyst` on Copilot. The agent received both tools with their descriptions and schemas. It called both: `tool_call custom.lookup_owner {path: src, description: ...}` and `custom.lookup_owner_mcp {path: docs, ...}`. Copilot raised no permission prompt for the `custom.*` tools.
2. One `custom_tool_request` per call, tied to the `tool_call` by `call_id`. HTTP: host, `/owner`, status 200, ms, bytes. MCP: `tools/call` on `lookup_owner`. They carry no arguments, headers or answer. The `tool_result`s carry the services' JSON.
3. The agent answered with the JSON note, and `artifact_written notes.json` followed.
4. `writes_planned` and `gate_waiting` held one plan: action `call_tool`, tool `custom.post_release_note`, the expected URL and version, and the body built from `notes.json`. The stub had received no write by then.
5. After approval there was exactly one write. It carried an `Idempotency-Key`, `Agentic-Run`, `Agentic-Node: publish` and `Agentic-Tool: custom.post_release_note@1`, and the stub's body was exactly the planned one. `write_checked` was `as_planned`, and the run completed.

## The secret
The token was searched for in:
- the run's event stream and `run_events.payload`;
- the workspace's audit log and `audit_events.details`;
- `runs.custom_tools`;
- the API log (554 KB), the worker log and the stub's log.

There were 0 hits. The audit rows for tools hold ids, host, `writes` and sizes only.

## Result and gaps
- The intent holds on a real provider. An agent calls an HTTP tool and an MCP tool, and a writing tool runs once, after a gate, with its plan shown and checked.
- Nothing in the run contradicted the tests, so no lessons entry was added.
- Small things seen, not fixed:
  - The API's test route sends an empty `Agentic-Node` header.
  - The run's `estimated_usd` read as null on the clone, although `usage` events carried a cost.
  - The agent called both tools in parallel, which worked.
- Not exercised in the real run: a retried step (the key's stability is covered by tests), a 4xx or a timeout from the service, and an HTTPS endpoint (the stub is plain http inside the allowed range).

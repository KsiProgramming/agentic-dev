# Plan: MCP explorer

Before group 1, read `specs/lessons.md` (10, 14, 26 and 27 apply directly) and tech-stack → "User tools (15.4)" and "Tools in the UI (15.7)". Before group 5, read `web/AGENTS.md`, tech-stack → "UI design system" and `design-language.md`.

The addition of 2026-12-22 (schema-driven forms, rendered output, inspection of every tab) continues in [schema-forms.md](schema-forms.md).

## 1. Spike on real servers
- [x] A throwaway script, not committed, that connects through `guarded_client` to: the Python stub, the reference server (`npx @modelcontextprotocol/server-everything streamableHttp`) and DeepWiki (`https://mcp.deepwiki.com/mcp`).
- [x] For each server, write down:
  - the protocol version and capabilities;
  - what Ping can use;
  - the raw messages seen on wrapped transport streams;
  - the notifications received between requests (GET stream or `Client.listen`);
  - what happens after 60 s idle and after 1 MB on that stream;
  - what a sampling, roots or elicitation request turns into.
- [x] `findings.md` in this folder answers the open questions. If a finding breaks a decision in `requirements.md`, stop and ask the user.

## 2. Guard and session core (`packages/tools/src/agentic_tools/custom`)
- [x] `net.py`: limits for a long-lived stream (per event, no idle read timeout), chosen per request and off by default. Its errors are kept apart from `GuardedTransport.error`. A test proves the worker's and the Test route's limits did not change.
- [x] `explorer.py`: `ExplorerSession`, sharing `McpSession`'s task-owned connection rather than copying it. It has a recording transport, the notification stream of each protocol generation, `terminate_on_close=True`, and `ping`, the four lists (paged, SDK cache bypassed), `read_resource`, `get_prompt` and `call_tool`.
- [x] The exchange buffer: sequence numbers, 200 entries or 4 MB, 256 KB per body, redaction, and a dropped count.
- [x] `client_request_refused` added to the fixed codes in `agentic_runtime.custom_tools`.
- [x] `testing.py`: a stub MCP server with tools (read-only and not), text, Markdown, JSON, HTML and binary resources, a template, a prompt with arguments, a notification sent between requests, and a sampling request. Tests run on both protocol generations (client `mode`).

## 3. API routes (`packages/api/src/agentic_api/custom_tools`)
- [x] `explorer.py`: the session registry on `app.state` (limits, 60 s idle, 30 min lifetime, a sweep, close on secret change and in the lifespan's shutdown).
- [x] The routes and models of `requirements.md`, with `operation_id`s, the SSE frame schemas and the fixed error codes. A session belongs to one workspace and one connection; anything else is a `404`.
- [x] The audit writers in `agentic_store.custom_tools`. `tool_connection.listed` gains which list was read; 15.7's `remote-tools` route keeps working.
- [x] Tests in `packages/api/tests/test_explorer.py`, run from `packages/api`.
- [x] Regenerate `web/src/api/schema.d.ts`, once.

## 4. Dev stub
- [x] `scripts/dev/team_tool_stub.py`: resources, a template, a prompt and a read-only tool over MCP, plus `POST /announce`, which makes the MCP server send a list change between requests. Update its header.

## 5. Shared web pieces
- [x] `forms/schema-form`: a `number` kind, with tests. 15.7's Test panel then draws number arguments too.
- [x] `Duration`: a precise mode in milliseconds, and its line in tech-stack → Display values.
- [x] A Markdown component for untrusted content, taken from `runs/console/agent-message.tsx`: no raw HTML, no images, and a link that is only a query string is not followed inside the app.
- [x] `DefinitionForm`: the "new" mode accepts a prefilled connection, server tool, description and id.

## 6. Connection page
- [x] `web/src/app/tools/connections/[id]/page.tsx`, breadcrumbs in `components/shell/nav.ts`, and "Explore" on MCP cards in `connections-view.tsx`. An HTTP connection's page says only MCP servers can be explored.
- [x] `web/src/tools/explorer/`: `use-explorer-session.ts` (connect, `EventSource`, close when leaving, Reconnect), then one file per tab.
- [x] Overview, and Ping in the header.
- [x] Tools, with Try (confirmation dialog) and "Make a team tool" (a sheet, then `/tools/[id]`).
- [x] Resources and templates, and Prompts.
- [x] History and Notifications, with "Refresh" on a list that changed.
- [x] Every tab has its loading, empty, error, not offered and session ended states. Component tests cover each.
- [x] The way in (added 2026-12-22): "Explore MCP server" in the Tools header and in `⌘K` (`?explore=1`), and a saved MCP connection opens its explorer. `AddConnectionDialog` moves from `ConnectionsView` to `ToolsView`.

## 7. End to end, specs and real runs
- [x] `web/e2e/explorer.spec.ts` follows the "Done when" path, started like `tools.spec.ts` (`E2E_TEAM_TOOL_URL`). Add the page to `a11y.spec.ts` and `layout.spec.ts`.
- [x] By hand: the reference server, DeepWiki and the Copilot run of `validation.md`. Record what they teach in `lessons.md`.
- [x] Specs:
  - tech-stack: a "MCP explorer (15.8, API contract)" section, the audit table's new actions, and decisions-log rows for the live session, affinity and History capture;
  - roadmap: the 15.8 row links this plan and says what Ping does on 2026-07-28;
  - `CHANGELOG.md` under `[Unreleased]`.
- [x] Docs: `deployment.md` (affinity, and the API's "stateless" line), `team-tools.md`, `security-model.md`.

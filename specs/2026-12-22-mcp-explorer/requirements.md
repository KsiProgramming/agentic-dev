# MCP explorer

Roadmap phase: 15.8
Branch: plan/15.8-mcp-explorer

## Context

Schema-driven tool forms and rendered output were added to this phase on 2026-12-22: [schema-forms.md](schema-forms.md).

Adding an MCP connection (15.4, 15.7) shows only the server's tools, and only inside the "New tool" form. A tech lead cannot see the server's resources or prompts, try a call before defining a tool, or judge what the server would give an agent. 15.7's run against DeepWiki made the gap plain. Milestone 15 works this phase right after 15.7, and it needs nothing from 15.5 or 15.6.

The row exists only on `roadmap/15.8-mcp-explorer` (PR #304, open), so this branch starts from that one, not from `main`. Merge #304 first, then rebase.

It builds on:
- 15.4's guarded client (`agentic_tools.custom`: `GuardedTransport`, `McpSession`, fixed `CallError` codes, redaction of the connection's secret);
- 15.7's Tools pages, definition form, Test panel and `SchemaFields`;
- principle 5 (server content is data), principle 6 (every request is visible) and rule 11 (never HTML);
- REST plus SSE, the platform's only live transport (tech-stack → Backend).

It unblocks 15.9 (resources and prompts in flows), which reuses the resource and prompt reading code.

**User's choices.** The whole roadmap row, with a **live session** held by the API. A spike first, then the API, then the screens. Proof by the stub and e2e, by real third-party servers, and by a real Copilot run.

**What reading the code showed.**
- `mcp` 2.3.0 speaks two protocol generations: the `initialize` handshake (up to 2025-11-25) and 2026-07-28 (`server/discover`). The new one removed `ping`, and change notifications come from a `subscriptions/listen` stream instead of the standalone GET stream.
- The guard caps each response body at 1 MB in total and ends a read after 60 s without data. The SDK gives up on the GET stream after 2 failed attempts. A long-lived notification stream would stop silently, so it needs its own limits.
- `docs/operations/deployment.md` calls the API stateless and asks for at least two replicas. A live session breaks that for this feature.
- `Duration` shows "<1s" below one second, so it cannot show a latency. `SchemaFields` cannot draw a non-integer number.

## Scope

### In scope

- **Explorer sessions (API).** One live MCP session per open explorer page, held in the memory of the API process that opened it. Routes are under `/tool-connections/{id}/explorer-sessions`, all with `?workspace_id=`:

  | Route | Does |
  |---|---|
  | `POST` (collection) | Connects. Returns `session_id`, the server's name, title, version and instructions, `protocol_version`, capabilities and `expires_at` |
  | `DELETE /{sid}` | Closes the session, on the server too |
  | `GET /{sid}/events` | SSE: `exchange` (metadata only), `notification` and `closed` (with a reason); `Last-Event-ID` replays from the buffer |
  | `GET /{sid}/exchanges/{seq}` | One request and its response as JSON |
  | `POST /{sid}/ping` | The method used, whether it answered, and `ms` |
  | `GET /{sid}/tools`, `/resources`, `/resource-templates`, `/prompts` | The lists, always read from the server (no SDK cache) |
  | `POST /{sid}/read-resource` | `{uri}`, or `{uri_template, values}` expanded by the server side with the SDK's `UriTemplate` |
  | `POST /{sid}/get-prompt` | `{name, arguments}` |
  | `POST /{sid}/call-tool` | `{name, arguments, confirm}` |

- **Session limits.** A session closes 60 s after its last event stream and request, and after 30 minutes in any case. At most 10 per workspace and 20 per process (`429 too_many_sessions`). Replacing the connection's secret closes its sessions, and so does API shutdown. An unknown, closed or other process's session is `404 session_gone`.
- **Guard.** Every request, the notification stream included, goes through `GuardedTransport`. The long-lived stream gets its own limits: 1 MB per event, no idle read timeout, and the session's lifetime as its end. Its failure never becomes the error of another request. The worker's calls keep today's limits unchanged.
- **Server requests are not answered.** Sampling, roots and elicitation are not declared as capabilities. If a server asks anyway, it is refused and the action fails with the fixed code `client_request_refused`; the History shows it.
- **History.** Every JSON-RPC message of the session, the handshake included, as sent and received: method, status, `ms` and sizes, each opening its request and response in `JsonView`. Bodies are redacted for the connection's secret. HTTP headers are never captured. A body over 256 KB is cut and says so. The buffer holds 200 exchanges or 4 MB, oldest dropped first, and the screen says when entries were dropped. Nothing is stored in Postgres.
- **Notifications.** Those the server sends at any time in the session: list changes, log messages and progress, in order, with their JSON. A list change marks that list as out of date with a "Refresh" action; it does not reload by itself.
- **Ping.** `ping` on handshake servers. On 2026-07-28 servers it times `server/discover`, and the screen names the method it used.
- **Trying a tool.** Arguments are checked against the input schema first (`input_invalid`, nothing sent). A tool whose annotations do not say `readOnlyHint: true` needs `confirm: true`; the API refuses it otherwise (`write_not_confirmed`), so the confirmation is not only in the screen.
- **Finding it.** Added after the user could not find the explorer in the console: the Tools header has "Explore MCP server" on both tabs, `⌘K` has the same command, and both open "Add connection" at `/tools?explore=1` with Kind MCP and Authentication None (a public server then needs only an id, a name and its URL). Saving any MCP connection opens its explorer.
- **Connection page** at `/tools/connections/[id]`, opened that way or from an "Explore" action on MCP connection cards. It connects when it opens. `PageHeader` holds the name, the URL, Ping and Disconnect or Reconnect. Tabs:
  - **Overview:** server name and version, protocol version, capabilities offered or not, and the server's instructions as text.
  - **Tools:** description, input and output schemas, annotations; "Try" with a form drawn from the schema; the result shown as 15.7's Test shows it; and "Make a team tool".
  - **Resources:** resources and templates. A template's variables are fields. A read is shown as text, sanitised Markdown (`text/markdown`) or `JsonView` (JSON). HTML is shown as text. A binary resource shows its type and size only.
  - **Prompts:** arguments as fields, and the rendered messages with their role.
  - **History** and **Notifications**, with counts.
  - A capability the server does not offer says so in its tab, as an `EmptyState`.
- **Make a team tool** opens 15.7's definition form as a sheet, prefilled with the connection, the server tool, its description and a suggested id. The three legs still have no default.
- **Two shared pieces:** a `number` field kind in `SchemaFields`, and a precise mode on `Duration` ("184 ms").
- **Audit, never content:** `tool_connection.session_opened`, `.listed` (with which list), `.resource_read`, `.prompt_rendered` and `.tool_tried`. They hold the connection id, host, outcome code, counts and sizes, plus the prompt's or tool's name. Never a URI, arguments or an answer.
- **Docs:** `docs/operations/deployment.md` (session affinity for this path with several API replicas), `docs/integrations/team-tools.md` and `docs/security/security-model.md`.

### Out of scope

- Resources and prompts in flows, and publishing a prompt (15.9).
- stdio servers (plugin nodes, 10.1), and OAuth sign-in to an MCP server.
- Resource subscriptions, argument completion and setting the server's log level.
- Keeping a session or its History after the page closes, or sharing one between people.
- Sessions that survive an API restart or move between replicas.
- Downloading or previewing binary resources.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Session | Live, held by the API for as long as the page is open | User's choice. It shows notifications sent between requests and suits servers that keep state. |
| Transport to the browser | REST actions plus one SSE stream | The stack's only live pattern, with typed routes in OpenAPI. A WebSocket would avoid the replica problem, but it is a second transport with its own origin checks and no generated types. |
| Several API replicas | Session affinity on the explorer path; without it, `session_gone` with a Reconnect | Follows from the live session. Routing through Redis is a lot of machinery for a tool a tech lead opens now and then. Nothing else in the API loses its statelessness. |
| Where the History is captured | On the JSON-RPC messages, by wrapping the SDK's transport streams | It shows what was really sent, handshake and retries included, not a reconstruction. The credential travels in HTTP headers, so it is never in a captured message. |
| History over SSE | Metadata only; a body is fetched when opened | A 1 MB answer should not be pushed to a page that may never open it. |
| Ping on 2026-07-28 | Time `server/discover` | That protocol has no `ping`. The screen and the History name the real method (principle 6). |
| Confirmation to try a tool | Enforced by the API unless `readOnlyHint` is true | Same rule as 15.4's test route. The hint comes from the server, so the dialog says the call is real. |
| Connecting | When the page opens; reconnecting is always a click | Opening the page is the request to explore. An automatic reconnect would keep calling a team's server from a forgotten tab. |

## Open questions

These are for the spike (plan, group 1), which records its answers in `findings.md`:
- Does the reference "everything" server or DeepWiki speak 2026-07-28, or is our Python stub the only modern server we can test?
- Which refusal does the SDK raise on each protocol generation when a server asks for sampling, roots or elicitation?
- Do any servers refuse the notification stream? The Notifications tab must then say that only notifications sent during a request are shown.

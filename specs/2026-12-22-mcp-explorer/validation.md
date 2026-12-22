# Validation: MCP explorer

## Done when (from roadmap)
> On a connection to an MCP server that offers tools, resources and prompts, a tech lead lists all three, reads a resource, renders a prompt with its arguments, tries a tool and makes a team tool from it, with no JSON typed; Ping answers with its latency and the History shows each of those requests with its response

The schema-driven forms and rendered output have their own checks in [schema-forms.md](schema-forms.md); both lists must pass.

## Automated checks

Run Python tests per package, and API tests from `packages/api`. Never run `packages/sandbox/tests` whole, and never start a second compose worker: both delete the dev stack's sandboxes.

- [x] Session core (`packages/tools/tests/test_explorer.py`), on both protocol generations:
  - the four lists, paging included; a resource read by URI and by template; a prompt rendered; a tool called;
  - the History holds the handshake and every request with its response, and never the connection's secret, even when the server echoes it;
  - a notification sent between requests arrives;
  - sampling, roots and elicitation requests are refused as `client_request_refused`;
  - Ping uses `ping` or `server/discover`, and reports the one it used.
  - *Run 2026-12-22:* `packages/tools/tests/test_explorer.py` passes.
- [x] Guard: the notification stream outlives 60 s idle and 1 MB in total (with shortened limits in the test); an event over the cap closes it; its failure does not fail another request; a redirect or a private address is refused on it; the worker's limits are unchanged.
  - *Run 2026-12-22:* in the same file.
- [x] API (`test_explorer.py`):
  - `422 not_mcp` for an HTTP connection; `404` for another workspace's connection or session, and for a session used through another connection;
  - `404 session_gone` after idle, lifetime, `DELETE` and a replaced secret; `429` over the limits;
  - no session or task is left after the app shuts down;
  - `write_not_confirmed` unless `readOnlyHint` is true, and `input_invalid`, with nothing sent to the server in either case;
  - `Last-Event-ID` replays with no gap and no duplicate;
  - audit rows hold no URI, arguments, answer or secret.
  - *Run 2026-12-22:* first run with Docker; all of `test_explorer.py` and `test_explorer_stream.py` pass.
- [x] Vitest: each tab's states (loading, empty, error, not offered, session ended); HTML shown as text; a binary resource named only; Markdown with no image, no raw HTML and no in-app link; the confirmation before a tool that is not read-only; the prefilled definition form with unanswered legs; the `number` field; the precise `Duration`; "Refresh" after a list change.
  - *Run 2026-12-22:* the whole web suite, 1992 passed in 142 files.
- [x] `ruff`, `pyright`, `pnpm lint`, `pnpm typecheck` and `pnpm test` are clean.
  - *Run 2026-12-22:* all clean; `pnpm format:check` too.
- [x] e2e: `explorer.spec.ts` runs the "Done when" path on the real stack with no JSON typed, then triggers `/announce` and sees the notification. `a11y.spec.ts` finds no serious issue. `layout.spec.ts` shows no horizontal page scroll at 375, 768 and 1440 px.
  - *Run 2026-12-22:* `explorer.spec.ts` 1 passed against the dev stack; the explorer and tools cases of `a11y.spec.ts` and `layout.spec.ts` 20 passed. It ran with a throwaway global setup, because the repo's own needs the fake providers and the stack runs real ones.

- [x] The way in: component tests for the header button on both tabs, the preselected dialog, the redirect of a saved MCP connection (and none for HTTP) and the `⌘K` command; `explorer.spec.ts` enters through the button and checks Back; the `?explore=1` dialog is in the a11y and layout specs.
  - *Run 2026-12-22:* web suite passed; `explorer.spec.ts` and `tools.spec.ts` 1 passed each and the a11y and layout cases 20 passed, on the dev stack's database. The two functional specs ran against a temporary second API (private networks allowed) and a dev web server, so the running api kept its sessions.

`explorer.spec.ts` is skipped without `E2E_TEAM_TOOL_URL`, so a green CI does not prove it ran. Run it locally and paste its result in the PR.

## Manual / demo checks
- [x] **Reference server.** Run `npx @modelcontextprotocol/server-everything streamableHttp` with `USER_TOOLS_ALLOWED_NETWORKS` covering it, and add it as a connection with no auth. In the UI:
  1. List its tools, resources and prompts.
  2. Read a text resource, a binary one and one from a template.
  3. Render a prompt with arguments.
  4. Try a tool that takes numbers.
  5. Ping.
  6. Open each of those entries in the History and compare it with what the screen showed.
  7. Wait more than 2 minutes, then check that notifications still arrive.
  - *Run 2026-12-22:* `server-everything` 2.5.0 on protocol 2026-07-28. 23 tools, 8 resources and 5 templates, 4 prompts listed; a Markdown, a text-template and a blob-template resource read; `args-prompt` rendered; `get-sum` 2.5 + 4 = 6.5; Ping 13 ms. The History held what the screens showed (the tool and resource counts match; prompt names were not counted). After 150 s idle, `notifications/tools/list_changed` still arrived, and the tools tab offered Refresh.
- [x] **DeepWiki** (`https://mcp.deepwiki.com/mcp`): what it does not offer says so, and trying a tool asks for confirmation (it gives no `readOnlyHint`).
  - *Run 2026-12-22:* it says it gives no notification stream and lists no resources or prompts; `read_wiki_structure` asked for confirmation, then answered; Ping 250 ms.
- [x] **Session end.** Restart the API with the page open: the page says the session ended, and Reconnect works.
  - *Run 2026-12-22:* the page said "The session has ended. The API no longer knows it." and Reconnect opened a new one.
- [x] **Real Copilot run.** Make a team tool from the explorer, test and publish it, grant it to an agent node, and run on GitHub Copilot. Read the run step by step in the console: the agent called the tool, and no event holds a secret. Record the run id here.
  - *Run 2026-12-22:* run `855788b9-8422-4b4a-84a3-58476442d203` (model `mai-code-2-flash`), tool `custom.owner_explorer_158` made from the explorer, tested and published. The workflow and the run were started through `POST /runs`, not the builder. The agent called the tool once and answered `team-docs`; the connection's secret is in no run event, worker log or API log.
- [x] Look at every tab at 375 and 1440 px, in light and dark.
  - *Run 2026-12-22:* screenshots of all six tabs against the stub at 375 and 1440 px, light and dark; no horizontal page overflow measured. Found and fixed: nested collapsed JSON looked open and empty.

## Inspection of every tab on real servers

Run 2026-12-22 in a browser at 1440 and 375 px (the list and what to look for are in [schema-forms.md](schema-forms.md)). No horizontal page overflow and no page error on any view looked at. `right`: read and correct. `fixed`: a fault found, fixed and tested. `listed`: kept, with the reason below. `-`: the server offers nothing there.

| Server | Overview | Tools | Resources | Prompts | History | Notifications |
|---|---|---|---|---|---|---|
| Shopping (Wherbi) | fixed (1) | right | right | listed (a) | right | right |
| Weather (Open-Meteo) | fixed (1) | fixed (1, 2) | right | right | right | right |
| PubMed | right | right | right | right | right | right |
| MeteoSwiss | right | right | right | right | right | right |
| Hugging Face | right | right | right | right | right | right |
| Microsoft Learn | right | fixed (3, 4) | - | - | right | right |
| Open Library | right | right, listed (b) | right | - | right | right |
| Context7 | right | right | right | - | right | right |
| DeepWiki | right | fixed (5), listed (c) | - | - | right | right |
| Reference server | right | right | right | right | right | right |
| Team stub | right | right | right | right | right | right |

- **Fixed.** (1) Markdown in instructions, descriptions, prompt messages and field help showed as source. (2) Long field help in the data view stood in a narrow column, screens tall. (3) A second text block after the JSON made the whole answer show as raw JSON. (4) Documents inside data fields showed as source, then as a tall narrow table column. (5) A text that the data only wrapped showed as plain text.
- **Listed.** (a) Wherbi's prompts and five of its resources are in Dutch: the server's content, whatever the request asks for. (b) The JSON view shows `\n` and `\"`, as JSON does. (c) `read_wiki_contents` answers more than 1 MB and fails at the cap (`response_too_large`).
- **Test panel and tool page:** the same Rendered and JSON output, checked on a stub team tool.
- **States:** a session ended by Disconnect was looked at (reference server, Open-Meteo), "not offered" on the servers above. Connecting, a failed call and an empty list are covered by component tests only.
- **A wrong credential** reads "the endpoint could not be reached": the fixed codes of 15.7 have no other for a refused MCP handshake.
- **Dark theme:** the nested form and a table result (stub), a Markdown result (Open-Meteo) and a 70 KB History entry (reference server), not every server.
- The servers other than the stub, the reference server and Microsoft Learn's tool result were last looked at before the final changes to how text is drawn; those are covered by tests.

## Merge criteria
- [x] This branch is up to date with `main`. It holds the commits of #304, so #304 need not be merged first.
- [ ] All checks above pass, in CI where CI runs them.
- [x] `findings.md` answers every open question of `requirements.md`.
- [x] tech-stack, roadmap, `CHANGELOG.md` and the three docs pages are updated in the same PR.
- [x] No secret in any response, SSE frame, History entry, log, audit row or screenshot.
  - *Run 2026-12-22:* History redaction and audit tests; 0 occurrences of the stub token in the Copilot run's events, the worker log, the API log and the console pages. SSE frames are the History's own entries.
- [ ] Every rule in `CLAUDE.md` → Frontend holds, or a break is stated in the PR and in tech-stack.

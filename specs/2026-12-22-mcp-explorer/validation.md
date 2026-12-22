# Validation: MCP explorer

## Done when (from roadmap)
> On a connection to an MCP server that offers tools, resources and prompts, a tech lead lists all three, reads a resource, renders a prompt with its arguments, tries a tool and makes a team tool from it, with no JSON typed; Ping answers with its latency and the History shows each of those requests with its response

## Automated checks

Run Python tests per package, and API tests from `packages/api`. Never run `packages/sandbox/tests` whole, and never start a second compose worker: both delete the dev stack's sandboxes.

- [ ] Session core (`packages/tools/tests/test_explorer.py`), on both protocol generations:
  - the four lists, paging included; a resource read by URI and by template; a prompt rendered; a tool called;
  - the History holds the handshake and every request with its response, and never the connection's secret, even when the server echoes it;
  - a notification sent between requests arrives;
  - sampling, roots and elicitation requests are refused as `client_request_refused`;
  - Ping uses `ping` or `server/discover`, and reports the one it used.
- [ ] Guard: the notification stream outlives 60 s idle and 1 MB in total (with shortened limits in the test); an event over the cap closes it; its failure does not fail another request; a redirect or a private address is refused on it; the worker's limits are unchanged.
- [ ] API (`test_explorer.py`):
  - `422 not_mcp` for an HTTP connection; `404` for another workspace's connection or session, and for a session used through another connection;
  - `404 session_gone` after idle, lifetime, `DELETE` and a replaced secret; `429` over the limits;
  - no session or task is left after the app shuts down;
  - `write_not_confirmed` unless `readOnlyHint` is true, and `input_invalid`, with nothing sent to the server in either case;
  - `Last-Event-ID` replays with no gap and no duplicate;
  - audit rows hold no URI, arguments, answer or secret.
- [ ] Vitest: each tab's states (loading, empty, error, not offered, session ended); HTML shown as text; a binary resource named only; Markdown with no image, no raw HTML and no in-app link; the confirmation before a tool that is not read-only; the prefilled definition form with unanswered legs; the `number` field; the precise `Duration`; "Refresh" after a list change.
- [ ] `ruff`, `pyright`, `pnpm lint`, `pnpm typecheck` and `pnpm test` are clean.
- [ ] e2e: `explorer.spec.ts` runs the "Done when" path on the real stack with no JSON typed, then triggers `/announce` and sees the notification. `a11y.spec.ts` finds no serious issue. `layout.spec.ts` shows no horizontal page scroll at 375, 768 and 1440 px.

`explorer.spec.ts` is skipped without `E2E_TEAM_TOOL_URL`, so a green CI does not prove it ran. Run it locally and paste its result in the PR.

## Manual / demo checks
- [ ] **Reference server.** Run `npx @modelcontextprotocol/server-everything streamableHttp` with `USER_TOOLS_ALLOWED_NETWORKS` covering it, and add it as a connection with no auth. In the UI:
  1. List its tools, resources and prompts.
  2. Read a text resource, a binary one and one from a template.
  3. Render a prompt with arguments.
  4. Try a tool that takes numbers.
  5. Ping.
  6. Open each of those entries in the History and compare it with what the screen showed.
  7. Wait more than 2 minutes, then check that notifications still arrive.
- [ ] **DeepWiki** (`https://mcp.deepwiki.com/mcp`): what it does not offer says so, and trying a tool asks for confirmation (it gives no `readOnlyHint`).
- [ ] **Session end.** Restart the API with the page open: the page says the session ended, and Reconnect works.
- [ ] **Real Copilot run.** Make a team tool from the explorer, test and publish it, grant it to an agent node, and run on GitHub Copilot. Read the run step by step in the console: the agent called the tool, and no event holds a secret. Record the run id here.
- [ ] Look at every tab at 375 and 1440 px, in light and dark.

## Merge criteria
- [ ] #304 is merged and this branch is rebased on `main`.
- [ ] All checks above pass, in CI where CI runs them.
- [ ] `findings.md` answers every open question of `requirements.md`.
- [ ] tech-stack, roadmap, `CHANGELOG.md` and the three docs pages are updated in the same PR.
- [ ] No secret in any response, SSE frame, History entry, log, audit row or screenshot.
- [ ] Every rule in `CLAUDE.md` → Frontend holds, or a break is stated in the PR and in tech-stack.

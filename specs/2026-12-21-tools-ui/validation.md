# Validation: Tools in the UI

## Done when (from roadmap)
> A tech lead adds a connection, defines, tests and publishes an HTTP tool from the Tools page, and grants it to an agent node from the side panel, with no JSON typed

## Automated checks
- [ ] API (`cd packages/api && uv run pytest tests/test_custom_tools.py`). `remote-tools`:
  - lists the stub MCP server's tools;
  - answers `422 not_mcp` for an HTTP connection and `404` for another workspace's connection;
  - returns fixed codes for a refused address and a timeout;
  - writes an audit row with no content.
- [ ] Shared fixture: Python and Vitest both accept and refuse exactly the schemas in `schemas/fixtures/tool-schemas.json`; the export script fails when the fixture is stale.
- [ ] Vitest (`cd web && pnpm test`):
  - Schema builder: round-trip; a schema with `oneOf` or `$ref` opens as JSON; duplicate and empty names are refused.
  - Definition form: the legs have no default; `writes` forces `sends_out`; each 422 code from the server lands on its field.
  - Connections: the secret input never shows a stored value; "Replace secret" sends only the new secret.
  - Test panel: success, failure (code shown), and output and input schema problems; a writing tool asks for confirmation before `write: true` is sent.
  - Publish dialog: warns about an untested version.
  - Picker:
    - granting emits the `tools` change and the `custom_tools` pin in one edit;
    - removing the last use removes the pin;
    - a writing tool is disabled for an agent and allowed for a tool node;
    - "Use vM" updates the pin.
- [ ] `pnpm lint && pnpm typecheck`: no raw colours and no arbitrary sizes.
- [ ] e2e (`pnpm test:e2e`):
  - `tools.spec.ts` follows the "Done when" path on the stack with the stub tool and ends with the workflow validating with no issue, typing no JSON.
  - `a11y.spec.ts` covers `/tools`, the Connections tab and `/tools/[id]` with no serious axe issue.
  - `layout.spec.ts` screenshots at 375, 768 and 1440 px show no horizontal page scroll.

## Manual / demo checks
- [ ] Start the stub: `TEAM_TOOL_TOKEN=secret uv run python scripts/dev/team_tool_stub.py --port 8765`, with `USER_TOOLS_ALLOWED_NETWORKS` covering it on the api and worker.
- [ ] In the UI:
  1. Tools → Connections → Add connection: HTTP, bearer, with the secret.
  2. New tool `owner`: path `/owner`, one required text field `path`, legs set.
  3. Save draft, Test with `{path: "docs"}`, and see `team-docs` with the schema checks passing.
  4. Publish.
- [ ] Builder: tick `custom.owner` on an agent node, and see validation pass with no `custom_tool_unpinned`. Add a second version, publish it, and see "v1 pinned · v2 available"; "Use v2" updates the pin.
- [ ] MCP connection: the remote tool select lists `lookup_owner`; its schema is read-only; the warning about `readOnlyHint` shows for `post_release_note` marked as not writing.
- [ ] Real Copilot run of that workflow: the agent calls `custom.owner`. Read it step by step in the console; the stub's `GET /received` shows the call, and no event carries the token.
- [x] Look at every new screen at 375 and 1440 px, in light and dark (layout screenshots read, 2026-12-21).
- [x] Real Copilot run of the HTTP stub flow: run `a01d97a0-ae25-4630-bda4-0d48c7147f41` called `custom.owner_...`, the stub's `GET /received` shows it, and no event carries the token.
- [x] Real Copilot run of the MCP path against a public server (DeepWiki, `https://mcp.deepwiki.com/mcp`, no auth), built from the UI: connection, tool from the server's list (`read_wiki_structure`, legs no/yes/yes, writes no), Test on `modelcontextprotocol/python-sdk` (HTTP 200, 4069 B, schema checks pass), publish, grant from the side panel. Run `53164a25-6afa-47ae-9893-61f7827da5c9` on Copilot (`said-labani_clza`): `tool_call`, `custom_tool_request` (host `mcp.deepwiki.com`, status 200, 2014 ms), `tool_result`, and a two-sentence answer, read in the Activity and Events tabs; no secret in any event.

## Merge criteria
- [ ] All checks above pass in CI.
- [ ] Specs updated in the same PR:
  - tech-stack ("Tools in the UI (15.7)", the remote-tools endpoint, a decisions-log row);
  - roadmap (15.7 row linked; Milestone 15 order 15.7 → 15.6 → 15.5 with its note);
  - `CHANGELOG.md` under `[Unreleased]`.
- [ ] No secret in any response, event, log or screenshot.
- [ ] Every rule in `CLAUDE.md` → Frontend holds, or a break is stated in the PR and in tech-stack.

# Plan: Tools in the UI

Before group 2, read `web/AGENTS.md`, `tech-stack.md` → "UI design system", `design-language.md` and `specs/lessons.md`.

## 1. API gaps and contract
- [x] `GET /tool-connections/{id}/remote-tools?workspace_id=` (`packages/api/src/agentic_api/custom_tools/routes.py`): MCP connections only (`422 not_mcp` for HTTP). It reuses the `tools/list` code that version creation uses, through the guarded client, and returns `{items: [{name, description, input_schema, output_schema, annotations}]}`. Errors are the fixed codes. An audit row `tool_connection.listed` carries the id, host and count.
- [x] Walk the screens' needs against the 15.4 answers (`ToolSummaryOut`, `ToolVersionResponse`, `ToolConnectionResponse`) and add only what is missing. Record each addition in tech-stack → "User tools".
- [x] API tests in `packages/api/tests/test_custom_tools.py`, run from `packages/api`.
- [x] Regenerate the OpenAPI types (`web/src/api/schema.d.ts`).

## 2. Schema builder (pure)
- [x] `web/src/tools/schema-builder.ts`: fields ↔ JSON Schema (object root; text, integer, number, boolean, string enum, arrays of scalars; description; required). `fromSchema` returns `{fields}` or `{unsupported: reason}`.
- [x] Shared fixture `schemas/fixtures/tool-schemas.json` with valid and refused schemas under the 4.2 port rules, written by `scripts/export_workflow_schema.py`. Python and Vitest tests read it.
- [x] Unit tests: round-trip, the unsupported fallback, and required or duplicate names.

## 3. Tools section, list and connections
- [x] Nav: a `Tools` item in `components/shell/nav.ts` (lucide `WrenchIcon`), `/tools` in `READABLE_IDS`, and `⌘K` entries for "New tool" and tools by id.
- [x] `web/src/app/tools/page.tsx` with `PageHeader` and the Tools and Connections tabs. `web/src/tools/api.ts` holds the TanStack Query hooks.
- [x] Tools list (a table from `md`, cards below) using `IdChip`, `RelativeTime` and the legs from `workflows/form/tool-legs.tsx`.
- [x] Connections: cards, the "Add connection" dialog and the "Replace secret" dialog, with secret inputs that never echo.
- [x] `LoadingState`, `EmptyState` and `ErrorState` on every view.

## 4. Tool page: definition, versions, test, publish
- [x] `web/src/app/tools/[id]/page.tsx`: the version list and the selected version, read-only.
- [x] `web/src/tools/definition-form.tsx`: connection-aware (HTTP path, or MCP remote tool from group 1), legs as required choices, `writes` forcing `sends_out`, the field builder and "Edit as JSON", and 422 codes mapped to fields. It serves both "New tool" and "New version".
- [x] `web/src/tools/test-panel.tsx`: arguments with `SchemaFields`, a write confirmation, and the result (status, `Duration`, sizes, `JsonView`, schema checks).
- [x] The publish dialog, with a warning when the version was not tested in this session.

## 5. Picker in the side panel
- [x] `web/src/workflows/ops.ts`: a helper that returns the ops to grant or ungrant `custom.<id>` (the node's `tools` or `tool`) and to keep `custom_tools` pins in step, adding the pin and removing it once nothing names the tool.
- [x] Agent tools field (`workflows/form/theme.tsx`): a "Team tools" group with legs, and writing tools disabled with the reason.
- [x] Tool node: team tools in the select, and `args` drawn from the pinned version's input schema.
- [x] "vN pinned · vM available" with "Use vM".
- [x] Component tests for the side panel and the picker.

## 6. End to end, specs and real run
- [x] e2e: start `scripts/dev/team_tool_stub.py` from the e2e setup (or as a compose service), with `USER_TOOLS_ALLOWED_NETWORKS` set for the stack. Add `web/e2e/tools.spec.ts`: add a connection, define an HTTP tool with the builder, test it, publish it, grant it to an agent node, and validate green with no JSON typed.
- [x] Add the new pages to `a11y.spec.ts` and `layout.spec.ts` (375/768/1440, light and dark).
- [x] Specs:
  - tech-stack: "Tools in the UI (15.7)" under the UI design system, the new endpoint, and a decisions-log row for the schema builder;
  - roadmap: the 15.7 row links its plan;
  - `CHANGELOG.md` under `[Unreleased]`.
- [x] A real Copilot run of the flow built from the UI, where the agent calls the stub's `owner` tool, read step by step in the console. Record anything it teaches in `lessons.md`.

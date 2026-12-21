# Tools in the UI

Roadmap phase: 15.7
Branch: plan/15.7-tools-ui

## Context

The roadmap's "Next up" line names Milestones 9 and 14. Both are done, so the first unplanned phase in file order was 15.5, "Definitions from Markdown". Its "Done when" needs a tool draft "edited and published from the form", and that form is this phase. **User's choice:** reorder Milestone 15 so that 15.7 comes first, then 15.6 (Skills in the UI), then 15.5. 15.5 then adds "Draft from a file" to forms that already exist. Phase numbers do not change. The roadmap rows move on this branch, with a note. The "Next up" line is still stale and needs its own small PR.

15.4 built user tools as a backend slice (`specs/2026-12-21-user-authored-tools/`, tech-stack → "User tools (15.4, API contract)"). It added tool connections with a write-only secret, immutable versions, publishing, a test route, pins in `custom_tools` and the guarded client. Today a team can only use them through the API. There is also a real gap in the builder: the side panel lists published `custom.*` tools in an agent's tools (from `GET /node-types?workspace_id=`), but ticking one does not pin it, so the workflow fails validation with `custom_tool_unpinned`.

It builds on:
- the design system and rules in `CLAUDE.md`, `tech-stack.md` → "UI design system" and `design-language.md`;
- `SchemaFields` (`web/src/forms/schema-form`), used by 15.2's run sheet for parameters;
- `tool-legs.tsx` (13.9 legs on the side panel);
- 15.2's publish sheet and its template badge, as the pattern for drafts and published versions.

It unblocks 15.5 (a README becomes a tool draft in this form) and 15.6, which reuses the page layout for skills.

## Scope

### In scope

- **A "Tools" section in the sidebar**, between Templates and Settings, at `/tools`. Its `PageHeader` has page tabs **Tools** and **Connections**. The tool page is `/tools/[id]`, and tool ids show in full in breadcrumbs (readable slugs, like `/workflows`). `⌘K` lists "New tool" and jumps to a tool by id.
- **Connections tab.** Connection cards in the `connection-card` pattern: name, kind (HTTP or MCP), `base_url` in mono, auth, and a secret state ("Secret set · …hint", or "Needs a secret" for auth that has none). Two dialogs:
  - "Add connection": id slug, name, kind, base URL, auth (none, bearer, or header with a header name) and an optional secret. A note says the URL can never change.
  - "Replace secret": write-only. The secret is never shown or echoed back.
- **Tools tab.** One row per tool: `custom.<id>` (an `IdChip`), description, connection, latest version, published version (or "Draft"), the three trifecta legs, "writes", and when it was updated. It is a table from `md` and cards below, with an `EmptyState` whose action is "New tool".
- **Definition form** ("New tool" and "New version"). The fields are:
  - id (new tool only) and connection;
  - HTTP: the `path`. MCP: a select of the server's tools, read through a new `GET /tool-connections/{id}/remote-tools`. The input schema then comes from the server and is read-only.
  - description, `timeout_s`, and `writes`;
  - the three legs as required yes/no choices with no default. `writes` forces `sends_out`, and a writing tool shows "runs only as a tool node after a gate".
  - the input schema and an optional output schema, built with a **field builder**. Each field has a name, type (text, integer, number, yes/no, choice from a list, list of text or numbers), a description and whether it is required. "Edit as JSON" is the escape hatch, and a schema the builder cannot edit opens there. The Done-when path needs no JSON.
  - The server's 422 codes appear on the field they name.
- **Versions and Test on the tool page.**
  - A version list, newest first, showing draft or published, `published_at`, and the MCP `warnings`.
  - The selected version's definition is shown read-only, with "New version" prefilled from it.
  - "Save draft" stores a version. Versions never change, so each save is a new version.
  - **Test** draws an arguments form from the version's input schema with `SchemaFields`. It shows the status, `Duration`, sizes, the output (`JsonView`, or the text as text), and the input and output schema checks with their problems.
  - Testing a writing tool asks for confirmation that it calls the endpoint for real (`write: true`).
  - **Publish** confirms in a dialog. The dialog warns when the version has not been tested in this session.
- **Picker in the side panel.**
  - Agent node: a "Team tools" group in the tools field lists published tools at their latest published version, with their legs. Ticking one grants `custom.<id>` and pins `custom_tools` in the same edit (`setParam` without `node_id`). A writing tool is listed but disabled, with the reason.
  - Tool node: the tool select includes team tools. Picking one pins it, and its `args` are drawn with `SchemaFields` from the pinned version's input schema.
  - A pinned version older than the latest published shows "v2 pinned · v3 available" with "Use v3".
  - When no node names a tool any more, its pin is removed in the same edit.
- **One small API gap:** `GET /tool-connections/{id}/remote-tools` lists an MCP connection's tools (`name`, `description`, `input_schema`, `output_schema`, `annotations`). It uses the guarded client and the same listing code that version creation uses, returns the same fixed error codes, and is audited with no content. Anything else missing that the screens turn up is added in group 1, kept as small as this, and recorded in tech-stack.

### Out of scope

- Drafting a tool from a README (15.5). Skills screens (15.6).
- Editing or deleting a connection, changing its `base_url`, deleting or unpublishing a tool (none exist in 15.4).
- Keeping test results across sessions, and a "must pass a test before publishing" rule.
- Request methods other than `POST`, OAuth credentials, plugin nodes (10.1).
- Schemas the builder cannot edit (`oneOf`, `$ref`, nested objects more than one level deep) stay JSON-only.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Order in Milestone 15 | 15.7, then 15.6, then 15.5 | User's choice. 15.5's "Done when" needs this form, and its skill drafts need 15.6's page. Tools first because the builder has a live gap (`custom_tool_unpinned`). |
| Where tools live | A top-level "Tools" section with Tools and Connections tabs | User's choice. Tool definitions are a library teams build and reuse, like Workflows and Templates, not a setting. 15.6 adds Skills beside it. |
| Schema editing | A field builder, with "Edit as JSON" as the escape hatch | "Done when" says "no JSON typed". The builder covers the shapes HTTP tools mostly take, and anything else stays editable as JSON. |
| Builder parity with the server | A pure module tested against a shared fixture of the 4.2 port rules, written by `scripts/export_workflow_schema.py` | As `template-parameters.json` did for 15.2: the web and the server cannot disagree on what is a valid schema. |
| Test before saving | Test runs on a saved draft version (the 15.4 route); no test-unsaved endpoint | Versions are cheap and immutable. The test result is tied to exactly the version that gets published. |
| Pinning from the picker | The grant and the `custom_tools` pin go in one edit; an unused pin is removed | It fixes `custom_tool_unpinned` at the source, and the workflow never carries dead pins. |
| Build order | API gaps first, then screens | User's choice. Regenerate `schema.d.ts` once, then build the screens on a stable contract. |

## Open questions

- Whether a tool node's `args_from` (a run artifact) needs a picker here, or stays an advanced field. The default is to keep it an advanced text field, and revisit if the real run shows a need.

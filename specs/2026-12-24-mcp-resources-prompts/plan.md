# Plan: MCP resources and prompts in flows

One PR, one commit per group. Groups 2 to 4 finish resources before groups 5 to 7 start prompts. Before group 4, read `web/AGENTS.md`, tech-stack → "UI design system", "Skills in the UI (15.6)" and "MCP explorer (15.8)", and `design-language.md`. Read `specs/lessons.md` first, 16, 21, 24, 25, 26 and 29 above all.

## 1. Checks and contract
- [x] Settle the two open questions in `requirements.md`. Then render prompts with markers on the stub, the reference server and the chosen third-party server. Record in `findings.md` what each did with the markers.
- [x] tech-stack: "MCP resources and prompts (15.9, API contract)", a line in "What an agent is told", and decisions-log rows. Roadmap: the "Plan:" link on 15.9.
- [x] Spec models: `AgentNode.resources`, `AgentNode.instructions_from`, `instructions` optional with "exactly one of the two" checked on the node. Resources are refused on a node with `review`.
- [x] Node manifest: `ui:field: resources` and `ui:field: instructions_from`, added to `UI_FIELDS`. Regenerate the JSON Schema, fixtures and the web client.

## 2. Resources: store, validation and grants
- [x] Alembic `0065_mcp_resources_prompts`: `runs.mcp_resources`, `runs.prompts`, and the `prompts`, `prompt_versions` and `prompt_publications` tables (append-only triggers, as `0062`).
- [x] `agentic_runtime.mcp_resources` (pure): the grant model, caps, framing and quoting (a closing tag in the text is broken, as `rules.quote`), and `PinnedResources`, keyed by node id (changed from `enter` and `leave`, see `findings.md`).
- [x] Grant matching in `agentic_tools`: exact, or template match, value checks and rebuilt URI. Table tests cover `..`, `%2e%2e`, `%2F`, extra query parameters, a multi-segment `{+path}`, another connection and another node's grant.
- [x] `spec/mcp_resources.py`: the issues, read from a connection catalogue loaded before the check, as skills are. Wire every caller of `validate_workflow` and `check_ops`; a caller that forgets fails closed.
- [x] Trifecta: `RESOURCE_MANIFESTS`, counted for nodes with grants. The registry test covers them, and a spec naming `resources.read` in `tools` gets `unknown_tool`.

## 3. Resources: runtime
- [x] Move `read_resource` from `ExplorerSession` to `McpSession`, so the worker and the explorer share one implementation and one redaction. Explorer tests stay green unchanged.
- [x] `McpResourceTools` executor. It shares a run's MCP sessions with the user tools, one per connection, and closes them with the run.
- [x] `to_request`: the "# Resources" section and the added tool. Tests assert what the agent **receives** (lessons 1) on both adapters, and for a map item, a loop pass, an orchestrator task and a called workflow.
- [x] `resource_read` event and `node_started.resources`, in `events.py` and the web's `EVENT_TYPES` (lessons 21).
- [x] Worker wiring, `create_run`, resume and rerun from a step.

## 4. Resources: screens
- [x] `web/src/workflows/form/resources-field.tsx`: connection, listed resources and templates, or a typed URI; the author's description; at most 8. The list comes through a short-lived explorer session, closed when the picker closes. A server that does not answer leaves typing available.
- [x] Activity: join `resource_read` to its call by node, connection and URI, never by order (lessons 25). Show it alone when no call row exists yet.
- [x] The rerun sheet edits grants, tested with a spec as the API returns it, nulls included (lessons 29).

## 5. Prompts: registry and capture
- [x] `agentic_runtime.prompts` (pure): slots, one-pass filling, caps (32,000 characters, 20 arguments), text from messages, and the hidden-text rule moved out of `definition_drafts` so both share it.
- [x] Move `get_prompt` to `McpSession`, as in group 3. Capture: markers, slots, the per-argument report, and sample values after a refusal. It keeps no session, so any API replica can answer.
- [x] API: `POST /tool-connections/{id}/prompt-captures`; `POST` and `GET /prompts`, `GET /prompts/{id}`, `GET` and `POST /prompts/{id}/versions`, `POST /prompts/{id}/publish`, `GET /prompts/{id}/used-by`. Codes and `404` rules as `/skills`. Audit without text.

## 6. Prompts: engine
- [x] `spec/prompts.py`: the issues and the pins, called workflows included.
- [x] One function resolves a node's instructions. Use it in `to_request`, the run record, "Ask a run why" and every other reader of `AgentNode.instructions`; search for all of them.
- [x] `node_started.prompt`. Template parameters: `instructions_from.arguments.*` in `BINDABLE`, with the shared fixture regenerated.
- [x] Test: a newer published version and a server that is down do not change what a run is told. The server changing its own prompt was checked in real run 3 (`findings.md`), not by a test.

## 7. Prompts: screens
- [x] Explorer's Prompts tab: "Publish as team prompt" opens the capture sheet (report, editor, preview, hand-placed slots, what was left out).
- [x] `/tools` "Prompts" tab and `/tools/prompts/[id]`, reusing `VersionList`, `PublishDialog` and the skills' Compare. "Capture again" shows the difference before saving a draft.
- [x] Side panel: the switch, the version, the arguments, the preview and "Use vM". Switching is one edit of two ops, so one undo brings the old instructions back. The publish-template sheet lists the arguments.
- [x] Activity and the step's details name the prompt and version. `⌘K` finds a prompt by id.

## 8. Proof and docs
- [x] `web/e2e/mcp-flows.spec.ts` on the local stack, and the new screens in `a11y.spec.ts` and `layout.spec.ts`.
- [x] The hostile resource case and the real Copilot runs in `validation.md`, with results in `findings.md`. Add a lesson for anything the tests missed.
- [x] Docs: `docs/integrations/mcp-resources-and-prompts.md`, the security model and the data model. `CHANGELOG.md` under `[Unreleased]`.

# Plan: Templates as published workflows

Contract first: the pure binding rules and their shared fixture, then storage, then the API, then the web, then the specs and a real run. The project stays working after each group: until group 3, nothing reads the new columns and every promoted template behaves as in 9.9.

Read `specs/lessons.md` (rules 1, 17 and the template rules) before group 1.

## 1. Parameters contract (engine, pure)

- [x] `packages/engine/src/agentic_engine/templates/parameters.py`:
  - [x] Models `ParameterTarget {node_id?: NodeId, path}` and `TemplateParameter {key (^[a-z][a-z0-9_]{0,39}$), title (≤ 80), description? (≤ 300), required, targets (1–8)}`, `extra="forbid"`. At most 20 parameters, unique keys.
  - [x] `TEMPLATE_ICONS`: a fixed tuple of lucide names (about 12: `file-text`, `shield-check`, `bug`, `git-pull-request`, `wrench`, `flask-conical`, `book-open`, `rocket`, `search`, `package`, `layers`, `workflow`), exported as an enum.
  - [x] `UNBINDABLE`: the deny list (`id`, `type`, slots, `tools`, `hub.tools`, `provider`, `paths`, `protect`, every gate parameter, a tool node's `tool`, the args of `OUTWARD_WRITE_TOOLS` and `repo.commitArtifacts`, CEL fields (`when`, `until`, `over`, a subflow's `input` and `workflow`), breakers and limits).
  - [x] `bindable_kind(spec, target) -> Kind | Refusal`: resolves the node, checks the path the way `_set_param` does (`agentic_engine.spec.ops`), reads the kind from the node manifest's `parameters` schema at the path, else from the current value (string, list of strings, integer, boolean). Kinds: `text`, `long_text` (the manifest's `textarea` widget), `text_list`, `choice`, `choice_list`, `integer` (with bounds), `boolean`.
  - [x] `check_parameters(spec, parameters) -> list[ParameterIssue]` (`{index, field, code, message}`): codes `parameter_unknown_node`, `parameter_invalid_path`, `parameter_path_not_allowed`, `parameter_kind_unsupported`, `parameter_kinds_differ`, `parameter_target_twice` (one path in two parameters), `parameter_duplicate_key`.
  - [x] `parameters_schema(spec, parameters) -> dict`: the JSON Schema `SchemaFields` draws (inline enums, `title`, `description`, `default` from the first target, `minimum`/`maximum`, `required` list).
  - [x] `bind(spec, parameters, values) -> WorkflowSpec`: checks the values against the schema (field errors as `ParameterValueError` naming the key), then one `setParam` per target through `apply_ops`. A value equal to the default makes no op.
- [x] `schemas/fixtures/template-parameters.json` (written by `scripts/export_workflow_schema.py`, as `node-types.json`): cases of (spec, parameters) → issues, (spec, parameters, values) → ops or a value error, and the kind of each bindable (node type, path) for the web. Engine test `packages/engine/tests/test_template_parameters.py` reads it and fails when it is stale.
- [x] `agentic_engine.templates.workspace`: `workspace_template(workflow_id, spec, parameters=())` takes the published parameters. `NoParameters` stays for a promoted template; a published one's `parameters_schema()` and `build(values)` go through `bind`.

## 2. Storage (migration and store)

- [x] Alembic `0061_published_templates`: on `workspace_templates` add `origin` (`varchar(16)`, not null, default `promoted`, check in (`promoted`, `published`)), `name`, `description`, `icon` (nullable; null on promoted rows), `parameters` (JSONB, default `[]`), `template_version` (int, null on promoted rows), `published_at` (nullable) and `withdrawn_reason` (`varchar(32)`, nullable). Add a unique index on (`workspace_id`, `workflow_id`, `template_version`) where it is not null. On `runs` add `template_parameters` (JSONB, nullable). Downgrade drops them. Existing rows stay `promoted` (migration test in `packages/api/tests/test_migrations.py`).
- [x] `agentic_store.models`: the new columns.
- [x] `agentic_store.workspace_templates`:
  - [x] `publish(session, workspace_id, workflow_id, version, *, name, description, icon, parameters) -> PublishedTemplate`: locks the `Workflow` row (as `refresh` does), withdraws the live row with `withdrawn_reason = "replaced"`, inserts the published row with `template_version = max + 1` and the version's current evidence, and audits `template.published` (with `replaces`).
  - [x] `unpublish(session, workspace_id, workflow_id)`: withdraws the live published row (`unpublished`), inserts `workspace_template_hidden` rows for that version and every older one, and audits `template.unpublished`. Raises `TemplateNotOfferedError` when nothing is published.
  - [x] `refresh`: when the live row is `published`, only update its evidence; never promote, move or withdraw it. Its `withdrawn_reason` is the rule's reason on a withdrawal (9.9's audit reason).
  - [x] `template_history(session, workspace_id, workflow_id)`: the published rows, newest first.
  - [x] `list_offered` returns `origin`, `name`, `description`, `icon`, `parameters`, `template_version` and `published_at`.
- [x] `agentic_store.audit`: `template.published` and `template.unpublished` in the action list, with their category (Workflows).
- [x] Store tests (Testcontainers): publish over nothing, over a promoted row, over a published row; unpublish hides older versions; `refresh` leaves a published row in place and still updates its evidence; a second workspace's rows are never read or written.

## 3. API

- [x] `packages/api/src/agentic_api/workflows/`, new routes:
  - [x] `POST /workflows/{id}/template {version, name, description, icon, parameters}` → `201 PublishedTemplateOut` (`workflow_id`, `version`, `template_version`, `name`, `description`, `icon`, `parameters`, `parameters_schema`, `requires`, `published_at`, `replaces`). `422 cannot_publish` with `issues` for a version that could not run (the 6.6 check); `422 invalid_parameters` with the `ParameterIssue`s; `404` for an unknown workflow or version.
  - [x] `POST /workflows/{id}/template/unpublish` → `204`; `404` when nothing is published.
  - [x] `GET /workflows/{id}/template` → `{live: PublishedTemplateOut | null, history: [{template_version, version, published_at, withdrawn_at, withdrawn_reason, replaced_by}]}`, plus `evidence` for each version the dialog may publish (`?version=n`: the counted runs and completed count, for the "run it for real once" warning).
- [x] `agentic_api.templates.routes`: `TemplateOut` gains `origin` (`promoted` | `published`, `null` for built-ins), `icon`, `template_version` and `published_at`. A published template's `parameters` is `parameters_schema(...)`, its `name` and `description` the row's. A promoted one is as in 9.9.
- [x] `POST /runs`: `StoredWorkflowRun.parameters: dict[str, JsonValue] | None`. With `parameters`, the version must be the live published template's (`409 template_not_offered`); `bind` applies them (`422` with `loc` `["body", "stored_workflow", "parameters", <key>]`), the result goes through the run's usual validation, and it is stored as `runs.spec` with `runs.template_parameters {template_version, values}`. Without `parameters`, a published template's run is as in 9.9 (the defaults). A rerun copies `runs.spec` and `template_parameters`.
- [x] `GET /runs/{id}` carries `template_parameters` (values shown as text in the console's Input).
- [x] Regenerate `web/openapi.json` and `web/src/api/schema.d.ts`.
- [x] API tests (`packages/api/tests/test_published_templates.py`): the Done-when end to end on the API (publish v2 with two parameters → listed with its schema → run with values → `runs.spec` holds them → publish v3 → v2 gone from the list), every refusal, unpublish, precedence over a promoted row, audit entries, and the workspace boundary.

## 4. Architect

- [x] `agentic_tools.architect.server`: `search_templates` entries for a published template carry `parameters` (`key`, `title`, `kind`, `default`). `propose_ops` `from_template {id: "workspace:…", parameters}` binds through `workspace_template(...).build`; a bad value or an unknown key is an `op_error` with code `template` naming the parameter. A promoted template still refuses parameters.
- [x] Update `FROM_TEMPLATE_REFERENCE` and `ARCHITECT_INSTRUCTIONS` (parameters by key; their text is data). Lessons 17: describe the argument by its fields.
- [x] `accept` and `launch` of a draft built from a published template make version 1 from the bound spec, and `based_on` records `parameters`.
- [x] Tests: `packages/tools/tests/test_architect_workspace_templates.py` (search shows parameters, a bound draft validates, refusals), `packages/worker/tests/test_architect.py` (a recorded round with `from_template` parameters). Re-run `architect_eval replay --check`; it must stay green.

## 5. Web

- [x] `@/templates/parameters`: the browser's `bindableKind` from the manifests, read against `template-parameters.json` in `parameters.test.ts`.
- [x] **Publish as template** (`@/workflows/publish-template`, `PublishTemplateSheet`): "Publish as template" in the builder header (latest saved version, no unsaved edits, no issues; else disabled with the reason, as Run and Publish). A sheet (side from 768 px, bottom below) with Name, Description, Icon (a radio grid of `TEMPLATE_ICONS`, each with an `aria-label`), the "Requires" chips, and Parameters: Add parameter → Title, Key (mono, following the title as a slug until edited), Help, Required, and "Sets" rows (a node select, then a field select of that node's bindable fields with its kind; Add another target, limited to the same kind; a refused field is shown disabled with its reason). The version's evidence ("3 runs · 2 completed" through the display components, or a warning: "No run of version N has completed yet. Run it once before teammates do."). Republishing prefills from the live template and says it replaces template version M. Cancel / Publish template; `422` issues show on their parameter and field; a toast on success.
- [x] **History sheet** (`@/workflows/history`): a "Template" section from `GET /workflows/{id}/template` (each template version: workflow version, `RelativeTime`, "Live", "Replaced by template version M" or "Unpublished"), with loading, empty ("Not published as a template.") and error with Retry. `TemplateBadge` (neutral, icon and label) on workflow versions published as a template, and in the builder's status line for the live one.
- [x] **Gallery** (`@/templates/template-gallery`): a published card uses its `icon` (`templateIcon` maps `TEMPLATE_ICONS`), its name and description, the "Requires" chips, `<workflow id> · version N` (mono), the evidence line or "Published <RelativeTime>". Its ⋯ menu (`aria-label` "More actions for <name>") has Edit in builder and Unpublish, confirmed ("Unpublish this template?" … Unpublish / Keep it). Promoted cards keep Hide.
- [x] **Run sheet** (`WorkspaceTemplateSheet` → `WorkflowRunSheet`): a `parameters` prop drawn with `SchemaFields` above the input; values sent as `stored_workflow.parameters`; a `422` on its field; `409 template_not_offered` in an `Alert` ("This template changed; reopen it from the gallery.").
- [x] **Console:** the run's Input shows the template parameters (title and value as text, `JsonView` for a list) when `template_parameters` is set.
- [x] Unit tests beside each component; `pnpm lint && pnpm typecheck && pnpm test`.
- [x] e2e `web/e2e/published-templates.spec.ts`: create a workflow, publish it with a text parameter bound to an agent's instructions and a whole number bound to a loop's `max_iterations`, start it from the gallery with new values, check the run's spec, publish a newer version, and check that the card points at it and the older one is gone. Then unpublish. Add the publish sheet and the gallery to `a11y.spec.ts` and `layout.spec.ts`. Written and checked with lint and typecheck; run by CI, not locally (the dev stack must not run e2e).

## 6. Specs, docs and the real run

- [x] `specs/tech-stack.md`: a "Published templates (15.2, API contract)" section after "Learning and workspace templates" (storage, binding, kinds, deny list, routes, run fields, precedence, audit), the out-of-scope line of 9.9's section updated, "Start and settings → From your workspace" and "Template fields" (published cards, parameters in the workflow run sheet), "Builder canvas" (Publish as template, History's Template section, `TemplateBadge`), and rows in the decisions log from this plan's Decisions table.
- [x] `specs/roadmap.md`: 15.2's row links this plan.
- [x] `specs/ideas.md`: the idea's open questions answered (paths as `setParam`; workspace only; the workspace publishes until users exist; built-ins stay code).
- [x] `docs/product/product-spec.md`: the tech lead's publishing flow.
- [x] `CHANGELOG.md`: an entry under `## [Unreleased]`.
- [x] Real run on Copilot (see validation): read step by step in the console. A gap found there gets a `specs/lessons.md` entry in this PR. Done on a clone of the dev database with the branch api and worker, a fake sandbox and Copilot: the bound folder reached the tool node, the bound instructions reached the agent, the answer fed from the tool node's artifact; a newer version replaced the older one in the gallery. No lessons gap found.

## Changes made while building

- `BINDABLE` is an allow list (not a deny list); `UNBINDABLE_TOOLS` removes the outward writers from `args.*`.
- `runs.template_parameters` already existed (0013); 0061 adds no run column.
- `PublishedTemplate.build_spec({})` returns the unbound spec; `require()` enforces required values only in `from_template`.
- `based_on` carries `bindings` so `template_start_in` re-binds the same values.
- The 422 response model is `WorkflowErrorDetail | InvalidParametersDetail`.
- A `POST /runs` with no `parameters` runs the stored version as saved; only a request with `parameters` checks required values.

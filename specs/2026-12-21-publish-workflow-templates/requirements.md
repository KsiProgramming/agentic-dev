# Templates as published workflows

Roadmap phase: 15.2
Branch: plan/15.2-publish-workflow-templates

## Context

A tech lead who builds a good flow in the builder cannot offer it to the rest of the team today. Templates are Python code (`agentic_engine.templates`), and the only stored workflows in the gallery are the ones 9.9 promoted on its own from runs and ratings. The mission names "publishing templates" as the tech lead's entry point ("Who we serve"). The roadmap puts 15.2 before the template library (Milestone 16) so that new templates are stored, published workflows and not code.

- **Builds on:** 9.9 (`workspace_templates`, one live row per workflow pointing at `(workflow_id, version)` with no spec copy; the "From your workspace" gallery section; `stored_workflow` runs; `architect.search_templates` and `from_template` on `workspace:<id>`). Also 6.6 (draft → published, `PublishDialog`), 5.1 (`setParam` paths), 5.3 and 5.4 (node manifests and their parameter schemas) and 5.7 (the History sheet). All of them are done.
- **Principles:** 1 (one spec: a template refers to a stored version and its parameters are `setParam` ops on it, never a second copy of the spec), 2 (safe by construction: a parameter cannot change what a run may do, and the bound spec is validated like any run), 3 (gates are untouched: no parameter reaches a gate's settings), 5 (template names and parameter values are data, shown as text), 6 (publishing and unpublishing are audited), 10 (the specs move in the same PR).
- **Tech stack:** "Learning and workspace templates (API contract)", whose decisions log says "15.2 adds its fields to the same row". Also "Workflows and graph operations", "Node manifests", "Start and settings → Template gallery / From your workspace / Template fields" and "Builder canvas → Composites / Versions".
- **Lessons:** "Run it for real once" (rules for templates): the dialog shows whether the version has a completed run and warns when it has none. Rule 1: a real run, read step by step, is part of done, because a bound parameter can change an agent's instructions.
- **Unblocks:** Milestone 16 (every library template is a published workflow), 17.3 (a quality gate on publishing), 15.5 (template definitions drafted from Markdown).

## Scope

### In scope

- **Publish as template:** from the builder, on a saved version with no issues. The person gives a name and a description (both prefilled from the spec), an icon (one of a fixed set) and zero or more parameters. The connections the template requires are worked out from the spec (`requires_of`) and shown, not chosen.
- **Parameters bound by path:** each parameter has a key, a title, optional help, `required` and one or more targets (`{node_id?, path}`, the addressing `setParam` uses; without `node_id`, the document's own params). Every target of a parameter has the same kind. The kind comes from the node manifest's schema at the path, or from the version's current value where the manifest has no schema there (a tool node's `args.path`). Kinds are those the run sheet's template fields already draw: text, long text, a list of text, one choice, a list of choices, a whole number (with its bounds) and yes/no. The default is the version's current value at the first target.
- **Paths that cannot be bound:** anything that changes what a run may do is refused at publish (`parameter_path_not_allowed`). That covers `id`, `type` and slots (as `setParam`), an agent's or hub's `tools`, `provider`, `paths`, `protect`, every gate parameter, a tool node's `tool`, a publisher's or Jira writer's arguments, CEL expressions (`when`, `until`, `over`, a subflow's `input` and `workflow`), and breakers and limits. The bound spec is still validated in full when a run starts.
- **Stored on 9.9's row:** `workspace_templates` gains `origin` (`promoted` | `published`), `name`, `description`, `icon`, `parameters`, `template_version` and `withdrawn_reason`. A publish withdraws the workflow's live row (promoted or published, reason `replaced`) and inserts the new one in the same transaction. The withdrawn rows are the template's history.
- **A newer publish replaces it:** publishing the same workflow again (a newer version, or the same version with new metadata) makes template version N+1, and the gallery shows only that one.
- **Precedence over 9.9:** while a workflow has a live published template, `refresh` only brings that row's evidence up to date and never promotes, moves or withdraws it. Publishing replaces a promoted row.
- **Unpublish:** withdraws the live published template (reason `unpublished`) and hides its version and every older one in `workspace_template_hidden`. Only a newer version that passes 9.9's rule can come back on its own. The workflow and its versions are untouched. The card's ⋯ menu offers Unpublish for a published template and keeps Hide for a promoted one.
- **Gallery:** a published card shows its icon, name, description, "Requires" chips, `<workflow id> · version N` (mono) and either the evidence line or "Published <RelativeTime>" when it has no counted runs. Its ⋯ menu has Edit in builder and Unpublish (confirmed). Promoted cards are unchanged.
- **Starting it:** the workflow run sheet draws the template's parameters through the existing `SchemaFields` renderer, above the input. `POST /runs` takes `stored_workflow.parameters`, checks the values against the template's schema (`422` on the field), applies them as `setParam` ops on the version's spec and validates the result like any run. The bound spec is the run's `runs.spec`, and the values are kept on the run, so a rerun runs the same spec.
- **Template history:** the builder's History sheet has a "Template" section listing each published template version (template version, workflow version, published `RelativeTime`, and "Replaced by template version M" or "Unpublished"). Workflow versions that were published as a template carry a neutral `TemplateBadge`.
- **The Architect fills parameters:** `architect.search_templates` returns a published template's parameters (key, title, kind, default). `propose_ops` `from_template {id: "workspace:…", parameters}` applies them with the same engine function, and a refusal is an `op_error` naming the parameter. `FROM_TEMPLATE_REFERENCE` and `ARCHITECT_INSTRUCTIONS` say so. A promoted template still takes no parameters.
- **Audit:** `template.published` (`workflow_id`, `version`, `template_version`, `parameters`: the count, `replaces` when there is one) and `template.unpublished` (`workflow_id`, `version`, `template_version`). Never parameter values or text.

### Out of scope

- Moving the built-in templates into storage. They stay code until Milestone 16 decides, one template at a time.
- Sharing templates across workspaces, and who may publish: there are no users yet, so the workspace is the actor (roadmap preamble).
- A quality gate that refuses a worse version at publish (17.3), and golden cases (17.1).
- Drafting a template's definition from a Markdown file (15.5).
- Parameters that grant tools, change providers, gates or limits (refused by design, see Decisions).
- Parameters of a composite other than its input (6.6's "not yet").
- Deleting a template's history rows.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where a published template lives | New columns on `workspace_templates` (`origin`, `name`, `description`, `icon`, `parameters`, `template_version`, `withdrawn_reason`), one live row per workflow as before | 9.9's decisions log: "15.2 adds its fields to the same row". One spec (principle 1): the row refers to a version and holds no spec. |
| Draft → published | A workflow's versions are drafts. A publish is an immutable template version (N+1) pointing at one workflow version. Editing a template means publishing again | Mirrors 6.6, where published versions never change. The withdrawn rows are the history, so no extra table is needed. |
| Separate from composite publishing | Publishing as a template does not write `workflow_publications` | A composite publication changes callers (`subflow_unpublished` for drafts). Offering a flow to teammates must not break workflows that call its drafts. |
| Person over rule | A live published row is never moved or withdrawn by `refresh`; a publish replaces a promoted row | The person chose what teammates see. 9.9's rule exists to find flows nobody published. |
| Unpublish | Withdraw and hide the version and every older one | A person who unpublishes does not expect the rule to bring an older version back the next day. A newer passing version may still come back, as with Hide. |
| How parameters bind | `{key, title, description?, required, targets: [{node_id?, path}] (1–8)}`, applied as `setParam` ops (one per target) on the version's spec | The roadmap's "bound to the spec by path as `setParam` does". One op path means one set of rules and one validator. |
| One parameter, several targets | Allowed, all of one kind | Chosen in the interview: one "Model" for every agent, one "Folder" for a scan and an agent. |
| Kinds | Text, long text, list of text, one choice, list of choices, whole number, yes/no; from the manifest schema at the path, else from the current value | They are what `SchemaFields` and the "Template fields" rule already draw, so the run sheet needs no new widget. |
| Paths that cannot be bound | `id`, `type`, slots, `tools`, `hub.tools`, `provider`, `paths`, `protect`, gate parameters, a tool node's `tool`, outward writers' args, CEL expressions, a subflow's call, breakers and limits (`parameter_path_not_allowed`) | A teammate starting a template must not change what a run may do or which way it flows beyond what the publisher reviewed (principles 2, 3). `requires_of` then cannot change with the values. |
| What a run of a template records | `runs.spec` is the bound spec; `runs.template_parameters` keeps `{template_version, values}`; `workflow_id` and `workflow_version` as in 9.9; `template_id` stays null | 9.9's decision: "A workspace run records its workflow". The values explain the spec, and a rerun copies `runs.spec`. |
| How a run asks for them | `POST /runs` `stored_workflow {id, version, parameters}`; `parameters` only for the version a live published template offers (`409 template_not_offered` otherwise) | No new run path (9.9). Values for a version no template offers have nothing to be checked against. |
| Icon | One of a fixed set of lucide names (`TEMPLATE_ICONS`, an enum in the engine and the OpenAPI) | It is validated server-side, has no uploads and is drawn by `templateIcon`. Free text would let a name reach the page as an icon lookup. |
| Shared fixture | `schemas/fixtures/template-parameters.json`: (spec, parameters, values) → ops or error code, plus the bindable kind of each (node type, path). Read by the engine and the web | The publish dialog lists the bindable fields from the manifests in the browser, so the two must agree, as `graph-ops.json` keeps `applyOps` alike. |
| "Run it for real once" | The dialog shows the version's counted runs (9.9's evidence) and warns, without blocking, when none completed | It follows the lessons' template rule without blocking a lead who ran it on another version. |

## Open questions

- None blocking. The exact deny list is written once, in the engine (`UNBINDABLE`), and pinned by the shared fixture. A field the fixture work finds ambiguous is refused, and the choice is recorded in tech-stack.

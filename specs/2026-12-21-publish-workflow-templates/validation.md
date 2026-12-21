# Validation: Templates as published workflows

## Done when (from roadmap)

> A tech lead publishes a workflow as a template, a teammate starts it from the gallery filling in its parameters, and a newer published version replaces it there

Made checkable: a stored workflow version is published with at least two parameters, one of them bound to two paths. A run started from its gallery card with non-default values has a `runs.spec` holding those values at every bound path, and an agent's Activity shows the bound instructions. Publishing a newer workflow version makes the card point at it, and the older template version no longer appears in `GET /templates`.

## Automated checks

- [ ] **Engine** (`packages/engine/tests/test_template_parameters.py`): every case of `schemas/fixtures/template-parameters.json` (kinds, issues, value errors, ops); every `UNBINDABLE` path refused with `parameter_path_not_allowed`; several targets of different kinds refused; a value equal to the default makes no op; a bound spec still fails validation when it should (`bind` is not a way around `validate_workflow`); the fixture is not stale.
- [ ] **Store** (Testcontainers): publish over nothing, over a promoted row and over a published row (template version N+1, `replaced`); unpublish withdraws and hides that version and older ones; `refresh` never moves or withdraws a published row but updates its evidence; audit rows `template.published` and `template.unpublished` carry no values; a second workspace is never read or written.
- [ ] **Migration** (`test_migrations.py`): `0061_published_templates` upgrades with existing 9.9 rows kept `promoted` and downgrades cleanly. Also run against a **clone** of the dev DB with the branch's API and worker as one-off containers, never the shared dev DB.
- [ ] **API** (`test_published_templates.py`, run from `packages/api`): the Done-when sequence on the API; `422 cannot_publish`, `422 invalid_parameters` (each code), `404`s; `POST /runs` with `parameters`: `422` on the field, `409 template_not_offered` for a version no live template offers, `runs.template_parameters` and `runs.spec` stored, a rerun runs the same spec; a run with no `parameters` uses the defaults; `GET /templates` lists the published row's name, icon and parameter schema; the existing 9.9 tests (`test_learning_api.py`) stay green.
- [ ] **Architect** (`test_architect_workspace_templates.py`, `test_architect.py`): `search_templates` shows parameters; `from_template` with values yields a valid draft whose spec holds them; bad values give an `op_error` naming the key; `architect_eval replay --check` stays green.
- [ ] **Web unit:** `parameters.test.ts` agrees with the fixture; `PublishTemplateSheet` (fields, kinds, same-kind targets, refused fields disabled with reason, the no-completed-run warning, `422` mapping, republish prefill); History's Template section (loading, empty, error, rows); the gallery's published card and Unpublish confirm; the run sheet's parameter fields and the `stored_workflow.parameters` body; the console Input's parameters.
- [ ] **Web gates:** `cd web && pnpm lint && pnpm typecheck && pnpm test`.
- [ ] **e2e:** `web/e2e/published-templates.spec.ts` (publish → start with values → newer publish replaces → unpublish), plus the publish sheet and gallery in `a11y.spec.ts` (axe at 375, 768 and 1440 px, light and dark) and `layout.spec.ts` (screenshots); `pnpm test:e2e` green. Compare any red spec with main's CI before blaming the branch.
- [ ] **Python gates:** ruff, pyright strict and the package test suites that the change touches. Never run `packages/sandbox/tests` as a whole.
- [ ] **CI:** every job green on the PR, the `Roadmap phase marked done` check included.

## Manual / demo checks

- [ ] **Real run (Copilot, read step by step in the console):** on the dev stack, build a workflow with an agent whose instructions are a parameter ("What should the writer document?") and a tool node `scan.lint` whose `args.path` is bound with the agent's focus folder to one "Folder" parameter. Publish it, then start it from its gallery card with values that differ from the defaults. In the console, check:
  - the run's Input lists both parameter values;
  - the agent's Activity and Input show the bound instructions (what the agent received, not only the spec);
  - `scan.lint` ran on the bound folder;
  - each step's answer is what the next one needs.

  Then publish a newer version and confirm that the card shows it and the older one is gone. Record anything a test did not catch in `specs/lessons.md`.
- [ ] **Look at the screens** at 375 and 1440 px, light and dark: the publish sheet (with three parameters, one with two targets), the gallery with a published and a promoted card side by side, the run sheet with parameter fields, the History sheet's Template section. No horizontal page scroll; every action reachable by keyboard; Unpublish confirms in a dialog.
- [ ] **Architect demo:** a goal close to the published template produces a draft `from_template` it with parameters, and the draft validates.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] The real Copilot run was read step by step, and its findings are in the PR description (and in `lessons.md` if something reached the run that tests missed).
- [ ] `specs/tech-stack.md` (new section, UI rules, decisions log), `specs/roadmap.md` (plan linked on 15.2), `specs/ideas.md` (open questions answered), `docs/product/product-spec.md` and `CHANGELOG.md` updated in the same PR.
- [ ] No palette colours, raw sizes or hand-made formats in the new components (`pnpm lint` clean); every value through `@/components/display`; names, descriptions and parameter values rendered as text.
- [ ] No parameter value appears in an audit entry; no secret in logs or events.
- [ ] The PR is opened with the `open-pr` skill and squash-merged by a person.

# Plan: Architect estimate and retrieval

Order chosen in the interview: estimator first, then the tools and the template base, then the draft's estimate, then the UI, then the real run. The project stays green after each group.

## 1. The estimator (pure)

- [ ] `packages/engine/src/agentic_engine/estimate.py`:
  - `Estimate` (Pydantic, `extra="forbid"`): `agents {min, max}`, `cost_usd {low, high}`, `active_ms {low, high}`, `basis` (`past_runs` | `list_prices` | `mixed`), `runs_used`, `based_on`, `unpriced_nodes`, `estimator_version`.
  - `EstimateInputs`: resolved providers and models (`resolve_providers`), `PriceTable` and credit price, `module_count`, and baselines `{node_id: {mean_usd, mean_active_ms, runs}}`.
  - `estimate_spec(spec, inputs)`: a walk over the tree.
    - Agent counts and cost ranges per kind: `map` (module count, else `max_items`), `loop` (1..`max_iterations`), `router` (cheapest and dearest branch), `orchestrator` (1..`max_workers`), `parallel` (sum).
    - The critical path for time, bounded by `max_concurrency`.
    - `ESTIMATE_TOKENS` and `ESTIMATE_MS` per kind (agent, reduce agent, router classifier, hub, worker).
    - Copilot with no baseline counts as unpriced.
- [ ] `packages/engine/tests/test_estimate.py`, with these cases:
  - a 2-agent sequence on list prices;
  - a map over 6 modules versus `max_items`;
  - a loop's range;
  - a router's cheapest and dearest branch;
  - parallel time equals the slowest branch;
  - every node has a baseline → `past_runs`;
  - some nodes have one → `mixed`;
  - a Copilot node with no history → unpriced and a lower bound;
  - waiting time never counts (gates add 0 ms);
  - each of the seven templates' default specs estimates without error.
- [ ] Export the JSON Schema of `Estimate` (`schemas/estimate.v1.json`) through `scripts/export_workflow_schema.py`.

## 2. Baselines with active time

- [ ] `agentic_store.baselines.baselines_in`: add `mean_active_ms` per node, from the node's `node_started` and end events (active stretches only). The 13.7 breaker keeps reading `mean_usd`; `runs.cost_baselines` stays compatible (extra key).
- [ ] `estimate_baselines(sessions, workspace_id, key, node_ids)`: the same query with no `MIN_RUNS` floor for the estimate. Even one past run is better than list prices, and `runs_used` says how many there were.
- [ ] Store tests: active time ignores waiting stretches, and another workspace's runs never count.

## 3. Templates become searchable

- [ ] `Template` gains `intents: tuple[Intent, ...]` and `keywords: tuple[str, ...]`, filled in for the seven templates.
- [ ] `agentic_engine.templates.search.rank_templates(query, intent, *, connections, successes)`:
  - lowercase word tokens with a small stop list, matched against keywords, name and description;
  - the score and `matched` words;
  - a missing connection lowers the rank.

  Tests: "document this repo" → `generate-docs` first; "audit security" → `audit-codebase`; "implement the Jira issue" with no Jira connection → `sdd` with `missing_connections: ["jira"]` and `sdd-spec-file` above it; ties broken by template order.
- [ ] `template_outline(template, parameters)`: node id, kind, depth and the first line of the role, from the built spec.

## 4. The two search tools

- [ ] `agentic_store.runs` (or a new `run_search.py`):
  - `search_runs(sessions, workspace_id, *, template_id, workflow_id, repo, status, limit)`: finished runs only, newest first, `limit` ≤ 20, input cut at 300 characters, agent executions counted from `node_started` of agent-like nodes;
  - `run_stats_by_source(...)` for the grouped summary and for `search_templates`' per-template stats (count, succeeded, median cost, median active time).
- [ ] `packages/tools/src/agentic_tools/architect/server.py`: `architect.search_templates` and `architect.search_runs` through `strict_tool`.
  - Their descriptions say when to use them and list their fields (lessons 16, 17).
  - Answers are compact JSON within `MAX_ANSWER_CHARS`; refusals are fixed texts (an unknown template id lists the ids).
  - The workspace's connections for `missing_connections` are read as `POST /runs` reads them.
- [ ] `ARCHITECT_TOOLS` and `ARCHITECT_MANIFESTS`: two entries with their legs (`search_runs`: private and untrusted). The registry test is updated. A workflow spec that grants them is still `unknown_tool`.
- [ ] Fixtures `schemas/fixtures/architect/search-templates.json`, `search-template-detail.json` and `search-runs.json`, plus tests that fail when they are stale.

## 5. A draft from a template, and an estimate per valid round

- [ ] `check_ops(..., require_rationale=True, require_all=False)`: with `require_all`, every node of the result needs a rationale.
- [ ] `DraftSession`:
  - `propose_ops` decodes `from_template {id, parameters?}`. It is refused on a `workflow_id` base with a fixed text and no round used (`propose-template-refused.json`).
  - The batch is applied to `template.build_spec(parameters)`. A `ValidationError` becomes `op_error {code: "template"}` and fails the round.
  - The session records `based_on`.
- [ ] After a valid round, `DraftSession` calls an injected `estimator(spec, based_on, base)` (built by the worker from the store: price table with overrides, resolved providers, the latest profile's module count, `estimate_baselines` of `based_on` or the base workflow) and adds `estimate` to the answer.
  - For a chat turn it also gets `estimate_before` for the base.
  - An exception becomes `estimate: null` with `estimate_error: "estimate_failed"`, logged, never shown to the model as a traceback.
- [ ] `architect.estimate` in the non-draft server: `validate`'s flat object, then `{estimate}`. Fixture `estimate.json`.
- [ ] `OPS_REFERENCE` documents `from_template` with an example. `ARCHITECT_INSTRUCTIONS` gets the Retrieve step. `CHAT_INSTRUCTIONS`: no `from_template`.
- [ ] `ArchitectDraft` gains `based_on`, `estimate`, `estimate_before` and `estimate_error`. These are stored in `result` (JSONB): no migration.
- [ ] `agentic_worker.architect`: wire the estimator, and pin the request in `test_the_draft_request_is_what_it_should_be` (six tools sorted, the new instructions) and in the chat request test. The CLI prints `based_on` and the estimate.
- [ ] Accept: a draft with `based_on` creates version 1 from the template's spec and version 2 from the ops. API test through `POST .../accept`, including `draft_no_longer_valid` when the template's parameters no longer validate.
- [ ] Tests:
  - a template round is applied whole;
  - a second round may drop the template;
  - an invalid round has no estimate;
  - template nodes without rationale give `missing_rationale`;
  - the estimate uses the template's baselines for the node ids it keeps.

## 6. API views

- [ ] `DraftView` and the thread's turn views gain `based_on` (`{template_id, template_name, parameters}`), `estimate`, `estimate_before` and `estimate_error`. Regenerate the OpenAPI client for `web/`.
- [ ] API tests: the view of a valid template-based draft; a chat turn with `estimate_before`; another workspace's draft is still `404`.

## 7. Web

Read `specs/tech-stack.md` → UI design system, `specs/design-language.md` and `web/AGENTS.md` first.

- [ ] `web/src/architect/estimate.tsx`:
  - `EstimateTiles`: two `StatTile`s, Estimated cost (`Money` `kind="price"` low – high, "at least" when unpriced) and Estimated time (`Duration` low – high);
  - `EstimateBasis`: one line in `foreground-secondary`;
  - `EstimateDelta`: for the proposal block.

  No new tokens, and no hand-formatted numbers.
- [ ] Draft page:
  - "Based on <template name>" or "Built from primitives" in the `PageHeader` metadata;
  - the tiles in the existing `StatStrip`;
  - the basis line under it;
  - nothing while the draft is not valid; "Estimate unavailable" when `estimate_error` is set.
- [ ] Chat proposal block: the estimate after the change and its delta, under the change list.
- [ ] Vitest:
  - the range formatting goes through the display components;
  - "at least" when unpriced;
  - the basis sentences for `past_runs`, `mixed` and `list_prices`;
  - the delta sign.
- [ ] `fake_scripts.py`: a goal draft searches and proposes from `generate-docs` with a rationale on every node; chat proposals carry an estimate. E2E: the draft page shows "Based on Generate docs" and both tiles; the proposal block shows the estimate. The axe and layout specs are updated at 375 and 1440 px.

## 8. Specs, real run and findings

- [ ] tech-stack:
  - "Architect tools": `search_templates`, `search_runs`, `estimate`, `from_template`;
  - "Architect drafts": `based_on`, `estimate`, `estimate_before`, accept from a template;
  - "Repo profile" / 13.7: the baselines' `mean_active_ms`;
  - UI design system "Architect drafts (9.4)" and "Architect chat (9.5)": the estimate and "Based on";
  - decisions log rows from requirements.md.
- [ ] roadmap: the 9.6 row links `specs/2026-12-03-architect-estimate-retrieval/`. `CHANGELOG.md`: an entry under `[Unreleased]`.
- [ ] Real run on Claude:
  - `uv run python -m agentic_worker.architect_draft --provider claude --name ... --goal "Document every module of this repo" --out <outside repo>.jsonl`, then the same goal from the web;
  - read each tool call in the Activity: search first, `from_template: generate-docs`, rationales, estimate in the answer;
  - then a goal no template fits ("count the TODOs per module and write a table"), which should be built from primitives.
- [ ] Accuracy check: accept the Generate docs draft, run it once, and compare actual `estimated_usd` and `active_ms` with the range.
- [ ] `findings.md` in this folder: what each run did, the comparison, and any change to `ESTIMATE_TOKENS` or `ESTIMATE_MS`.
- [ ] Copilot run if time allows (shows the unpriced path).
- [ ] `lessons.md`: an entry if a real run showed what the tests missed.

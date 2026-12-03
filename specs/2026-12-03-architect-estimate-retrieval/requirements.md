# Architect estimate and retrieval: `search_templates`, `search_runs`, `estimate`

Roadmap phase: 9.6
Branch: plan/9.6-architect-estimate-retrieval

## Context

9.1 to 9.5 (#277 to #281) made the Flow Architect a product feature. It reads the repo profile and the building blocks, hands in a draft as graph operations, repairs it within 3 rounds, gives every node a rationale, and talks about the draft on the canvas. Two steps of the product spec's design pipeline are still missing (`docs/product/product-spec.md` §5.3):

- **Retrieve (step 3):** "find the closest templates and past successful runs by intent and repo profile". Today the Architect builds every draft from primitives, even when "document this repo" is exactly the Generate docs template.
- **Estimate (step 6):** "expected agent count, token use, cost and wall time, from the profile and from past runs of similar flows". Today a person accepts a draft without knowing what it will cost to run.

The roadmap's "Done when": **the draft shows a cost and time estimate, and is based on the closest template.**

This phase adds:

- two read-only Architect tools, `search_templates` and `search_runs`;
- a way to start a draft from a template;
- an estimate that the platform works out, never the model, for every valid proposal.

It depends on:

- 9.1 to 9.5 (done);
- 3.1 (the price table) and 8.3 (provider resolution and Copilot credit prices);
- 13.7 (`cost_baselines`, what each node of a workflow usually costs).

It unblocks:

- 9.7: Autonomous mode can show the estimate before it starts;
- 9.8: "a hub's plan differs from the estimate" is one of its checkpoints;
- 9.9: promoted flows become templates that `search_templates` finds;
- 9.10: "cost compared with the best known template" (mission, success measures).

Principles and choices that drive it:

- **1, One spec:** a template-based draft is still the template's spec plus graph operations, checked by the one `check_ops`. Accepting it stores the template's spec as version 1 and the ops as version 2, as a blank base does today.
- **2, Safe by construction:** the platform computes the estimate and the ranking. The model never writes a number the person reads as the platform's. Choosing a template is refused on an edit base, so a chat turn cannot replace a person's workflow.
- **5, Data, never instructions:** past runs' inputs (which may come from Jira) and template text reach the Architect as tool answers, as data.
- **6, Transparency:** every figure says what it is based on ("from 7 past runs of Generate docs" or "from list prices and the repo profile"). A cost that cannot be priced says so; it is never shown as $0.
- **8, Truthful numbers:** the time estimate is **active time**, like every duration shown (CLAUDE.md rule 4). Time waiting at gates is never in it.
- **lessons 1, 16 and 17:** this phase changes what the Architect receives (two tools, a new step in its instructions, a new argument on `propose_ops`). So:
  - the request is pinned by a test;
  - each tool's description says when to use it and what its fields are;
  - the phase is done only after a real run has been read step by step.

## Scope

### In scope

- **The estimator** (`agentic_engine.estimate`, pure, no I/O): `estimate_spec(spec, inputs) -> Estimate`. Its inputs are the resolved providers and models, the price table and credit price, the profile's module count, and the per-node baselines it is given.
  - **Agents:** a range `{min, max}` of agent executions.
    - A `map` over the modules uses the profile's module count, else its `max_items`.
    - A `loop` runs 1 to `max_iterations` times.
    - A `router` counts its cheapest and its dearest branch.
    - An `orchestrator` counts 1 to its `max_workers`.
    - `parallel` adds its branches up.
  - **Cost:** a range `{low, high}` in USD.
    - A node with a baseline (13.7's `mean_usd`) uses it.
    - Any other agent-like node uses a fixed token allowance per kind (`ESTIMATE_TOKENS`, input and output) × its resolved model's list price, cache reads ignored.
    - A Copilot node with no baseline is **unpriced**: the estimate says so (`unpriced_nodes`) and the range is a lower bound. A Copilot price per model is not known to the platform (8.3).
  - **Active time:** a range `{low_ms, high_ms}` along the critical path.
    - `sequence` adds its steps; `parallel`, `map` and `orchestrator` take their slowest branch, bounded by `max_concurrency`.
    - Each agent takes its baseline's mean active time, else a fixed duration per kind.
  - **Basis:** `past_runs` (every agent-like node had a baseline), `list_prices` (none did) or `mixed`, plus `runs_used` and `based_on` (the template or workflow the baselines came from).
- **Baselines by node and source:** 13.7's `baselines_in` gains the mean active time per node beside `mean_usd`. A draft's estimate reads the baselines of the template it is based on. For a chat turn on a stored workflow, it reads that workflow's baselines. Node ids that a template keeps keep their history; new nodes are priced from the list.
- **`architect.search_templates {query, intent?, id?}`** (legs: none).
  - **Candidates:** the code templates (`TEMPLATES`), each given `intents` (`document`, `audit`, `implement`, `answer`) and `keywords`.
  - **Ranking:** deterministic, no embeddings. The score adds up:
    - the words of the query that match a template's keywords, name and description;
    - a match on `intent`;
    - whether the workspace has the connections the template `requires` (a missing one ranks it lower and is listed in `missing_connections`);
    - the template's past successes in this workspace.
  - **Answer:** the top 3 with:
    - `id`, `name`, `description`, `intents`, `requires`, `missing_connections`, `score`, and `matched` (the words that matched);
    - its parameters, compact (one line each, like the catalog);
    - an outline of the spec built with default parameters (each node's id, kind, depth and the first line of its role);
    - this workspace's runs of it: count, succeeded, median cost, median active time.
  - **With `id`:** one template in full: the parameters' JSON Schema and the default spec as JSON.
- **`architect.search_runs {template_id?, workflow_id?, repo?, status?, limit?}`** (legs: private and untrusted). This workspace's finished runs, newest first, at most 20.
  - **Each run:** `id`, the template or workflow (and version), `repo`, `status`, `failure_reason`, `active_ms`, `waiting_ms`, `estimated_usd`, `cost_complete`, the number of agent executions, `created_at`, and the run's input cut at 300 characters. The input is a person's or a Jira issue's text: data.
  - **Grouped summary:** one line per template or workflow with count, succeeded, median cost and median active time.
- **A draft may start from a template.** `propose_ops` gains an optional `from_template {id, parameters?}`.
  - **Where it is allowed:** on a blank base only. On a stored workflow (an edit base, every chat turn) it is a fixed refusal and uses no round.
  - **How the round works:** the batch is applied to the template's spec built with `parameters` (validated by the template's own params model), not to `blank_spec`.
    - Bad parameters fail the round with `op_error {code: "template", message}`.
    - Each round is still applied whole, so a later round may name another template or none.
  - **Rationale:** a template-based draft needs a rationale on **every** node of the result, the template's own included. `check_ops(..., require_rationale=True, require_all=True)` reports `missing_rationale` per node, and the Architect sets the template nodes' rationales with `setParam` in the same batch. This keeps 9.4's "a rationale per node".
  - **Recorded:** `ArchitectDraft.based_on {template_id, parameters}`, stored in `result` and shown in `DraftView`.
  - **Accept:** creates version 1 from the template's spec (with those parameters) and version 2 from the ops, as for a blank base.
- **Every valid proposal gets an estimate.** When a `propose_ops` round is valid, the platform estimates the resulting spec.
  - **What it is based on:** the draft's `based_on`, else the base workflow's baselines, else list prices.
  - **To the model:** the estimate is part of the tool's answer (`estimate`), so the Architect can say it in its summary.
  - **Stored:** in `ArchitectDraft.estimate`.
  - **Chat turns:** the base (the canvas as it stands) is estimated too, so a proposal can say what it adds (`estimate_before`).
  - **No crash:** the estimator never fails a round. An error leaves `estimate: null` with a fixed `estimate_error`.
- **`architect.estimate`** in the 9.2 server (outside a draft, like `validate`): the same flat object as `validate`, returning `{estimate}` or the refusal. It is for the probe and for 9.8. A draft session does not offer it, because each valid round already returns one.
- **Instructions** (`ARCHITECT_INSTRUCTIONS`): a "Retrieve" step after the profile.
  - Call `search_templates` with the goal's words and its intent.
  - When a template fits, start from it with `from_template` and change only what the goal needs.
  - Otherwise build from primitives and say why no template fitted.
  - `search_runs` is for checking what a similar flow cost and whether it worked.
  - The summary names the template it started from and the estimate.
  - `CHAT_INSTRUCTIONS`: no `from_template` in a turn.
- **What the Architect receives** is pinned:
  - `test_the_draft_request_is_what_it_should_be` (six draft tools, the new step);
  - the chat request test;
  - fixtures for every new answer shape: `search-templates.json`, `search-template-detail.json`, `search-runs.json`, `propose-valid-estimate.json`, `propose-template-refused.json`, `estimate.json`.
- **Web:**
  - **Draft page:** "Based on **<template name>**" in the header's metadata (or "Built from primitives"). Two more `StatTile`s, **Estimated cost** (`Money` low – high, with "at least" when unpriced) and **Estimated time** (`Duration` low – high, active time). The basis as one line under the strip ("From 7 past runs of Generate docs", "From list prices and the repo profile: no past runs yet").
  - **Chat proposal block:** the estimate after the change and its difference from now ("about $0.40–$0.90 per run, +$0.20").
  - **Drafts list:** unchanged.
- **The stack's fake Architect** (`fake_scripts.py`):
  - a goal draft calls `search_templates` and proposes from `generate-docs` with rationales;
  - a chat turn's canned proposal gets an estimate;
  - e2e asserts the tiles and the "Based on" line.
- **Real run:**
  - A draft via `architect_draft` and via the web, on a real provider, read step by step in the Activity. Check that the Architect searches, starts from the closest template, and that the page shows the estimate and its basis.
  - Then run the accepted draft once, and compare its cost and active time with the estimate (the accuracy check, recorded in `findings.md`; not a gate).
- **Specs:**
  - tech-stack: "Architect tools" gains the two search tools, `estimate`, and `propose_ops`'s `from_template`; "Architect drafts" gains `based_on`, `estimate`, `estimate_before` and accept from a template; the UI design system's "Architect drafts (9.4)" and "Architect chat (9.5)" gain the estimate and "Based on"; decisions log rows.
  - roadmap: the 9.6 row links this plan.
  - `CHANGELOG.md`: an entry.
  - lessons: an entry if the real run shows what the tests missed.

### Out of scope

- **Embedding or vector search.** No embedding provider fits "bring your own model access": Copilot offers none, and a Claude key gives none. Ranking is lexical and deterministic. A later phase may revisit it with real retrieval misses in hand.
- **A live estimate on the builder canvas** and `POST /workflows/{id}/estimate`. The product spec's "estimate updates as the graph changes" is left for a later phase; the estimator is pure, so it can be reused there.
- **Stored workflows and composites as templates.** Promotion is 9.9. Until then `search_templates` finds code templates, and a stored workflow's history is reached through `search_runs`.
- **Starting a chat turn from a template.** It would replace the person's workflow; a turn edits the workflow it is on.
- **Token use as a shown figure.** The estimate computes tokens for list prices but shows agents, cost and time only, which are what a person decides on.
- **Copilot list prices per model.** A Copilot node with no history stays unpriced and the estimate says so.
- **A budget check on the estimate** ("this draft would exceed the workflow's budget"). 9.7 decides how Autonomous mode uses the estimate.
- **Estimate accuracy as a CI metric.** That is 9.10; here it is one manual comparison.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Who computes the estimate | The platform (`agentic_engine.estimate`), for every valid proposal; the model only reads it | Principle 2: a number shown as the platform's is never a model's guess. It is deterministic and testable, and the same function serves 9.7, 9.8 and a later canvas estimate. |
| What the estimate is based on | 13.7's per-node baselines of the template or workflow the draft builds on (cost and, new, active time), else a per-kind token allowance × list price | Node ids kept from a template keep their history. List prices are the only honest figure with no runs. The basis is always shown (principle 6). |
| Copilot nodes with no history | Unpriced; the range is a lower bound with `unpriced_nodes` | The platform knows Copilot's price per credit, not credits per model call. Guessing would make a number look truthful when it is not (principle 8). |
| How templates are retrieved | Lexical, deterministic ranking over `intents`, `keywords`, name and description, plus connections and past successes; no embeddings | Only seven templates exist. There is no embedding provider under BYO model access. A ranking that can be tested exactly beats a fuzzy one at this size. |
| How a draft builds on a template | `propose_ops`'s optional `from_template {id, parameters}`, allowed on a blank base only, applied whole each round | The draft stays one batch on one base (9.3). A code template is a public, read-only builder, so naming one reaches no other workspace data. On an edit base it would replace a person's workflow, so it is refused. Rebuilding a 15-node template op by op would spend the 200-op cap and the rounds. |
| Rationale on a template's nodes | Required on every node of a template-based draft | 9.4's "a rationale per node" stays true. The template's nodes are part of the draft the person reads. |
| A separate `estimate` tool in a draft | No; each valid `propose_ops` answer carries the estimate. `architect.estimate` lives outside drafts, like `validate` | A free tool in a draft adds a call and nothing the round does not already give. Outside drafts it serves the probe and 9.8. |
| `search_runs` returns inputs | Yes, cut at 300 characters, legs private and untrusted | The input is what tells two runs of one template apart. The Architect has no write or egress tool, so the trifecta stays closed (13.9). |
| Order of work | Estimator, then tools and template base, then the draft's estimate and `based_on`, then web, then the real run | The user's choice. The pure function is pinned before anything is built on it. |
| Validation | Unit and store tests, a real provider run, and one accuracy comparison | The user's choice. The web checks of CLAUDE.md (lint, typecheck, unit, e2e with axe and layout) still apply to the UI change. |

## Open questions

- **Which provider the real run uses.** Copilot was the provider of 9.3 to 9.5's first runs, and Claude priced figures are the ones the estimate can show in full. The plan runs Claude first (the estimate is fully priced) and Copilot if time allows. Copilot shows the unpriced path.
- **The per-kind token allowances and durations.** They start from the real runs of 9.x and 13.x read from `runs` totals. The accuracy check says whether they are in the right range. If the gap is over 3× either way, `findings.md` says so and the constants change in this PR.
- **Whether the model uses `from_template` unprompted.** If the real run shows it building from primitives when a template fits, the instructions change and lessons gets an entry (rule 16).

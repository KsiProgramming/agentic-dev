# Validation: Architect estimate and retrieval

## Done when (from roadmap)

> Draft shows cost/time estimate and is based on the closest template

Made checkable:

1. For a goal a template fits ("Document every module of this repo"), the Architect calls `search_templates`, proposes with `from_template` naming the top-ranked template, and the draft records `based_on`.
2. The valid draft's page shows "Based on <template>", an Estimated cost range, an Estimated time range (active time) and the basis line.
3. Every figure comes from `estimate_spec`, not from the model's text.

## Automated checks

- [ ] **Estimator** (`packages/engine/tests/test_estimate.py`):
  - ranges for sequence, map (modules and `max_items`), loop, router, parallel and orchestrator;
  - `past_runs`, `mixed` and `list_prices` bases;
  - Copilot unpriced as a lower bound;
  - gates add no time;
  - all seven templates' default specs estimate.
- [ ] **Baselines** (store tests): `mean_active_ms` excludes waiting stretches; `estimate_baselines` has no `MIN_RUNS` floor; another workspace's runs never count; 13.7's breaker tests are unchanged and green.
- [ ] **Ranking** (`rank_templates`):
  - "document" → `generate-docs`;
  - "audit" → `audit-codebase`;
  - a Jira goal with no Jira connection lists `missing_connections` and ranks `sdd-spec-file` above `sdd`;
  - the order is deterministic on ties.
- [ ] **Tools** (`packages/tools` tests):
  - `search_templates` top 3, detail by `id`, unknown id refusal;
  - `search_runs` filters, finished runs only, `limit` ≤ 20, input cut at 300 characters, workspace scoped;
  - `architect.estimate` on a spec and on `workflow_id` + ops;
  - the registry test (server tools = `ARCHITECT_TOOLS` = manifests, legs set);
  - a workflow spec that grants them is `unknown_tool`.
- [ ] **Fixtures fresh:** `search-templates.json`, `search-template-detail.json`, `search-runs.json`, `propose-valid-estimate.json`, `propose-template-refused.json`, `estimate.json` and `schemas/estimate.v1.json`.
- [ ] **Draft session:**
  - `from_template` is applied whole per round, and a later round can drop it;
  - bad parameters give `op_error` `template`;
  - it is refused on an edit base with no round used;
  - template nodes need a rationale (`require_all`);
  - a valid round carries `estimate`, an invalid one does not;
  - an estimator exception gives `estimate_error` and the round still counts as valid;
  - a chat turn carries `estimate_before`.
- [ ] **What the Architect receives:** `test_the_draft_request_is_what_it_should_be` and the chat request test pin the six draft tools, the Retrieve step, the "no `from_template` in a turn" line and `OPS_REFERENCE`'s `from_template`.
- [ ] **API:**
  - `DraftView` and the turn view carry `based_on`, `estimate`, `estimate_before` and `estimate_error`;
  - accepting a template-based draft writes version 1 (the template's spec) and version 2 (the ops), with the same audit entries as a blank base;
  - `draft_no_longer_valid` when the template no longer builds.
- [ ] **Backend CI:** `uv run ruff check`, `ruff format --check`, pyright strict and the package tests run from each package directory (memory: API tests run from `packages/api`). Known red tests on main are compared with main's CI before anyone blames the branch.
- [ ] **Web (CLAUDE.md, required for any `web/` change):** `pnpm lint && pnpm typecheck && pnpm test`, plus `pnpm test:e2e` with:
  - the draft page's "Based on" line and estimate tiles from the fake Architect;
  - the proposal block's estimate;
  - the axe checks;
  - the layout screenshots.

## Manual / demo checks

- [ ] **Real run on Claude, template fits.** Run:

  ```bash
  cd packages/worker
  uv run python -m agentic_worker.architect_draft --workspace <id> --repo <owner/name> \
    --provider claude --name docs-draft --goal "Document every module of this repo" \
    --out <outside repo>/docs.jsonl --draft-out <outside repo>/docs.json
  ```

  Expected:
  - the JSONL shows `search_templates` before `propose_ops`;
  - `propose_ops` carries `from_template: {id: "generate-docs"}`;
  - every node has a rationale;
  - the valid answer carries `estimate`;
  - the CLI prints `based_on` and the ranges.
- [ ] **Same goal from the web.** Use the Describe a goal sheet. The draft page shows "Based on Generate docs", both tiles and the basis line. Read the Activity step by step (lessons rule 1).
- [ ] **Real run, no template fits.** Goal: "count the TODOs per module and write a table". The draft is built from primitives, the summary says why no template fitted, and the page shows "Built from primitives" with a `list_prices` basis.
- [ ] **Chat turn.** On the accepted workflow, ask "add a security reviewer before the PR". The proposal block shows the estimate after the change and a positive delta.
- [ ] **Accuracy check (recorded, not a gate).** Accept the Generate docs draft, run it once on the same repo, and record in `findings.md`:
  - the estimate's ranges;
  - the run's `estimated_usd` and `active_ms`;
  - the gap.

  A gap over 3× either way changes `ESTIMATE_TOKENS` or `ESTIMATE_MS` in this PR and says so.
- [ ] **Screens:** the draft page and the chat pane at 375 and 1440 px, in light and dark. Values come from `Money` and `Duration`, metadata is in `foreground-secondary`, and there is no horizontal scroll.
- [ ] **Copilot run, if time allows.** A Copilot node with no history shows "at least" and the basis names the unpriced steps.

## Merge criteria

- [ ] All automated checks above pass in CI.
- [ ] `findings.md` records the real runs and the accuracy comparison.
- [ ] tech-stack updated:
  - Architect tools and drafts contracts;
  - the baselines' `mean_active_ms`;
  - the UI design system's estimate and "Based on";
  - decisions log rows.
- [ ] The roadmap's 9.6 row links this plan; `CHANGELOG.md` has an entry under `[Unreleased]`.
- [ ] `lessons.md` has an entry if a real run showed what the tests missed.
- [ ] No repo content, tool answer or JSONL from the real runs is committed. No provider key or token appears in events or logs.

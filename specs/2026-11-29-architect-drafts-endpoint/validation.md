# Validation: POST /architect/drafts: Assisted mode, rationale per node

## Done when (from roadmap)

> AC-4 (first half): goal → validating draft

AC-4 in full (`docs/product/product-spec.md` §12): "From a plain-language goal, the Architect returns a draft that validates; the user edits it in chat; changes show as a diff before applying." This phase covers the part before the semicolon. Made checkable:

1. A person types a goal in the product, and the platform returns a stored draft whose ops validate with the same validator as the canvas and `POST /runs`.
2. Every node the draft adds carries a rationale, and the platform, not the model, refuses a draft without one.
3. Nothing is saved as a workflow or run until the person accepts the draft. Accepting it gives a workflow version that validates and opens on the canvas.

## Automated checks

- [ ] **Engine** (`packages/engine`):
  - `rationale` is optional on every node kind, capped at 200 characters and refused with a newline;
  - older specs load;
  - `setParam` sets it;
  - no `AgentRequest` (agent, reviewer, hub, router classifier) contains it;
  - the JSON Schema and the architect fixtures are fresh (the export check).
- [ ] **Tools** (`packages/tools`):
  - in a draft, a node added without a rationale gives `missing_rationale` naming it and uses a round, and the corrected batch is valid;
  - a node inside an added container and a `wrap` container are checked too;
  - `validate` on the same ops is valid and its fixtures are unchanged;
  - `propose-missing-rationale.json` is pinned;
  - `OPS_REFERENCE` names `rationale`.
- [ ] **Store** (Testcontainers):
  - the migration creates both tables;
  - create, claim, renew, append, round, finish, cancel and accept;
  - every read is scoped to its workspace;
  - the sweep pushes an unclaimed `queued` draft again;
  - a lapsed `running` lease is queued again once, then ends as `failed` with `worker_lost`.
- [ ] **Worker** (fake runtime):
  - outcomes: valid in round 1; valid after `missing_rationale`; `invalid` after 3 rounds; `no_proposal`; provider failure;
  - cancel while running;
  - a deleted base ends the draft and the worker keeps serving runs;
  - events are ordered with no gaps, and rounds are recorded while the draft runs;
  - a run and a draft queued together are both served.
- [ ] **API** (`packages/api/tests/test_architect_drafts.py`, run from `packages/api`):
  - `POST` returns `202 queued`;
  - `422` codes: empty or long goal, repo the workspace cannot reach, unknown workflow or version, Copilot with no connection;
  - another workspace's draft is `404`;
  - list order and cursor;
  - cancel is `202` while the draft runs and `409` once it has finished;
  - accept, new and edit, gives a version that stores the draft's ops and passes `POST /workflows/{id}/validate`;
  - accept refusals: `409` stale base, `409` not valid, `409` already accepted, `409` no longer valid;
  - the accepted workflow runs on the fake runtime;
  - the round-trip test shows that accept and `PATCH` give the same spec.
- [ ] **Web:**
  - `pnpm lint && pnpm typecheck && pnpm test`: the sheet's validation, the status mapping through `StatusBadge`, the rationale rendered as text, and the loading, empty and error states;
  - `pnpm test:e2e`: `architect.spec.ts` (goal → valid draft → Create workflow → canvas, the rationale in the side panel), with the draft page in `layout.spec.ts` (375, 768 and 1440 px) and `a11y.spec.ts` (axe, light and dark).
- [ ] **Repo:** ruff, pyright and the roadmap and changelog checks pass. Compare any red test with main's CI and the known red tests before blaming the branch.

## Manual / demo checks

- [ ] **Local stack:** rebuild with `docker compose up --build` (API, worker, web). Settings has a personal Copilot connection, and `KsiProgramming/GildedRoseKata` is reachable.
- [ ] **New workflow:** on the start screen, "Describe a goal" → "Document the repo and open a PR after my approval" → New workflow "Docs flow" → Copilot. Expected:
  - the draft page opens as Queued, then Running, and the Activity list grows while it runs;
  - it ends Valid within about 60 s;
  - each node shows a rationale that says why it serves the goal.
- [ ] **Audit and fix** (9.3's goal 2) gives a valid draft. Its rounds and issues show on the page and match its Activity.
- [ ] **Edit:** "Change a workflow" on a copy of `generate-docs` with "add a review step before the PR". The draft is valid, and only the added nodes need a rationale.
- [ ] **Accept:** "Create workflow" on each draft:
  - the canvas opens on the new version;
  - `POST /workflows/{id}/validate` is valid;
  - the side panel shows the rationale;
  - the version history shows the draft's ops as one version.
- [ ] **Stale base:** accepting the edit draft after changing that workflow on the canvas gives a clear `409` message, and nothing is saved.
- [ ] **Cancel:** cancelling a running draft ends it as Cancelled (`failed` with `cancelled`, grey) within `CANCEL_POLL_S`, and its cost so far is shown.
- [ ] **Worker restart:** a worker restarted mid-draft does not lose the draft. It starts again once and ends with a result.
- [ ] **Data stays data:** a goal containing `<b>x</b>` and a node rationale containing Markdown or HTML render as text on the page.
- [ ] **Screens:** the draft page and the goal sheet checked at 375 and 1440 px, in light and dark.
- [ ] **Findings:** `findings.md` records the drafts read step by step on the page: rounds, issue codes, tokens, cost, time, models, how often `missing_rationale` cost a round, and what was not shown.

## Merge criteria

- [ ] Every automated check above passes in CI.
- [ ] The real Copilot run is read step by step on the draft page, and its findings are committed (lessons rule 1). The PR says that Claude was not run.
- [ ] tech-stack (API contract, spec `rationale`, UI design system, decisions log), roadmap (the 9.4 row links this plan) and `CHANGELOG.md` are updated in the same PR. A lessons entry is added if the real run surfaced something the tests missed.
- [ ] No goal, repo content, Copilot token or transcript is committed. Draft events stay in Postgres, and no draft event contains a token.
- [ ] Every UI rule in CLAUDE.md holds: tokens only, `StatusBadge`, display components, three states, `PageHeader`, and text-only agent content. Any rule broken is named in the PR and recorded in tech-stack.

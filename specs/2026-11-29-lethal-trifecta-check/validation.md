# Validation: Lethal trifecta check

## Done when (from roadmap)

> A flow whose agent reads untrusted issues, reads a private repo and can post outward fails validation naming the three tools, and validates once the post is gated

Made checkable:
1. Take a root sequence `[spec_writer (agent: jira.getIssue, repo.read_file, writes spec.md), post (tool: jira.comment, body_from spec.md)]`. `POST /workflows/{id}/validate` returns a `lethal_trifecta` issue on `post` whose message names `jira.getIssue`, `repo.read_file` and `jira.comment`.
2. The same flow with a gate between `spec_writer` and `post` has no `lethal_trifecta` issue, and no other issue that blocks it from running.
3. A gate before `spec_writer` (and none after it) still gives the issue.

## Automated checks

- [ ] **Tool manifests** (`test_tool_manifests.py`):
  - one manifest per `PLATFORM_TOOL`;
  - every tool in `OUTWARD_WRITE_TOOLS` sends out and is not exempt;
  - no tool that sends out is in `AGENT_TOOLS`.
- [ ] **Trifecta check** (`test_trifecta.py`):
  - Done-when items 1 to 3;
  - router route, subflow and loop cases;
  - a `jira_issue` input as context;
  - an all-tool-node flow is not flagged;
  - exempt `build.restore`;
  - `jira.listTransitions` adds no untrusted leg;
  - an agent holding all three legs (stand-in manifest).
- [ ] **Templates.** Every built-in template validates with no `lethal_trifecta` issue.
- [ ] **Fixture.** The `node-types.json` stale-fixture test passes, and the JSON Schema export is committed.
- [ ] **API** (from `packages/api`). `GET /node-types` carries `tools` with legs for `agent`, `tool` and `orchestrator`, and an empty list for other kinds.
- [ ] **Engine suite.** `uv run pytest` for engine, runtime, tools and API, plus `ruff` and `pyright` clean. Never run `packages/sandbox/tests` whole (memory: its sweep wipes the dev stack's runs).
- [ ] **Web.** Run from `web/`:
  - `pnpm lint && pnpm typecheck && pnpm test`: legs in the tools field, and the issue on its card and in the issues list;
  - `pnpm test:e2e`: the axe checks (`a11y.spec.ts`) and the layout screenshots (`layout.spec.ts`) green.

## Manual / demo checks

- [ ] **Canvas demo.** On the local stack (`docker compose up`, the web at `localhost:3000`):
  - create a blank workflow and give `agent_1` the tools `jira.getIssue` and `repo.read_file` and `writes: spec.md`;
  - add a tool step `jira.comment` with `issue_from: request` and `body_from: spec.md`;
  - expect the card of the comment step to show the trifecta issue naming the three tools, and the issue count to include it;
  - add a gate between them, and the issue clears.
- [ ] **Legs.** The agent's side panel shows the legs beside each granted tool, and "Exempt" on a `build.restore` tool step shows its reason in its tooltip.
- [ ] **Screens.** Look at the canvas and the side panel at 375 and 1440 px, in light and dark. Expect no horizontal page scroll and neutral leg badges, with no status colour on them.
- [ ] **No real Claude run.** 13.9 changes nothing an agent receives (lessons rule 1 does not apply). Record that in the PR.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] tech-stack updated (tool layer bullet, node manifest contract, decisions-log rows), roadmap row linked to this plan, and a `CHANGELOG.md` entry under `## [Unreleased]`.
- [ ] The open question (Jira trigger without a `jira_issue` input) is settled in requirements or recorded as a known gap in tech-stack.
- [ ] Checked on a clean clone that the new modules are tracked (lessons rule 12: `git status --short` lists `tool_manifests.py` and the new tests).
- [ ] The PR is opened with the `open-pr` skill. A human squash-merges it.

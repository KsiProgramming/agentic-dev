# Plan: Lethal trifecta check

The engine comes first, then the API, then the web. The project keeps working after each group: groups 1 and 2 are engine-only, group 3 adds a field, and group 4 only reads it.

## 1. Tool manifests

- [ ] `packages/engine/src/agentic_engine/tool_manifests.py`: a `ToolManifest` model (`name`, `description`, `reads_private`, `reads_untrusted`, `sends_out`, `exempt: str | None`; frozen, `extra="forbid"`) and `TOOL_MANIFESTS` with one entry per `PLATFORM_TOOL`, using the legs table in requirements.
- [ ] Helpers: `tool_manifest(name)` and `legs(tools) -> Legs` (the union, with the tools behind each leg).
- [ ] Tests (`packages/engine/tests/test_tool_manifests.py`):
  - every `PLATFORM_TOOL` has exactly one manifest, and there are no extras;
  - every tool in `OUTWARD_WRITE_TOOLS` has `sends_out` and no `exempt`;
  - every tool with `sends_out` is out of `AGENT_TOOLS` (it stays a tool node only);
  - `exempt` is set only together with `sends_out`.
- [ ] Docstrings on `PLATFORM_TOOLS` and `AGENT_TOOLS` say that a new tool needs a manifest.

## 2. The trifecta check

- [ ] `spec/models.py`: add `"lethal_trifecta"` to `IssueCode`.
- [ ] `trifecta_issues(root, input_kind)`:
  - walk `iter_nodes` in run order and keep, for each leg, its first tool and node;
  - include `hub.tools`, review agents, router classifiers and reduce agents (model-driven, with no tools today, so they add no leg);
  - add the run's context: a `jira_issue` input counts as `jira.getIssue` on "the run's input", and a `spec_file` input as `repo.read_file`;
  - at each node whose tool has `sends_out` and no `exempt`, flag it when private and untrusted are both present, a model-driven node ran before it, and no gate in its scope comes after the last node that added a leg;
  - reuse the scope and `_runs_in` helpers of `jira_write_issues`, so a router's other route and a loop body behave the same way;
  - also flag an agent whose own tools hold all three legs.
- [ ] Wire it into `structure_issues`, with the workflow's `input` passed down from `validate_workflow`, so it runs on the expanded subflow tree.
- [ ] The message names the tools behind each leg, their nodes and where to put the gate (format in requirements).
- [ ] Tests (`packages/engine/tests/test_trifecta.py`):
  - the Done-when flow fails, naming `jira.getIssue`, `repo.read_file` and `jira.comment`, and validates once a gate sits between the agent and the comment;
  - a gate before the reads does not clear it;
  - a gate on another route of a router does not clear it;
  - a gate in a subflow's caller before the call, with the reads inside the subflow, does not clear it;
  - a `jira_issue` input with an agent that only reads the repo is flagged;
  - an all-tool-node flow is not flagged;
  - `build.restore` after an agent that read Jira is not flagged (it is exempt);
  - `jira.listTransitions` alone does not add the untrusted leg;
  - an agent granted all three legs is flagged on itself (with a stand-in manifest, since no such tool exists);
  - every built-in template (docs, audit, audit fix, plan-build-review, SDD and its variants, Jira answer, new repo) has no `lethal_trifecta` issue.

## 3. Legs in the node manifests (API)

- [ ] `nodes.py`: `NodeManifest.tools: list[ToolManifest]`, filled for `agent` (the `AGENT_TOOLS` entries), `tool` (all of `PLATFORM_TOOLS` except engine-only ones, matching its enum) and `orchestrator` (its hub's tools). Other kinds get `[]`. Composite manifests keep the subflow's `[]`.
- [ ] Run `scripts/export_workflow_schema.py` to regenerate `schemas/fixtures/node-types.json`. The stale-fixture test passes.
- [ ] Regenerate the API client types (`web/src/api/schema.d.ts`).
- [ ] API test: `GET /node-types` returns the legs for `agent` and `tool`, and an empty list for `gate` (run from `packages/api`).

## 4. Side panel legs (web)

- [ ] Read `web/AGENTS.md`, tech-stack → UI design system and `design-language.md` first.
- [ ] `@/workflows/node-types`: type `ToolManifest`, plus a lookup from a tool name to its manifest built from the fetched manifests (no hard-coded list).
- [ ] `@/workflows/form`: the tools widget (`checkboxes`) shows each tool's legs after its name:
  - neutral outline badges ("Private data", "Untrusted input", "Sends out"), using `text-caption` and `border-border`, with no status colours;
  - "Exempt" with its reason in a tooltip;
  - the badges have no tab stop, and each tool's leg list is in its accessible description.
- [ ] Look for an existing badge or chip primitive in `web/src/components` before adding one.
- [ ] Tests:
  - `builder.test.tsx` / form tests: the agent's tools field shows "Private data · Untrusted input" for `jira.getIssue`;
  - a `lethal_trifecta` issue from the validate mock shows on its card and in the issues list, naming the three tools.

## 5. Specs and changelog

- [ ] `specs/tech-stack.md`:
  - a "Lethal trifecta (13.9)" bullet in the tool layer (legs, the check, what clears it, exempt build egress, deterministic flows);
  - `tools` in "Node manifests (API contract)", and the "Not yet" line updated;
  - decisions-log rows for: repo and Jira reads as both legs, exempt build egress, run-order counting, the gate after the last leg, keeping the per-tool checks.
- [ ] `specs/roadmap.md`: add the `[Plan](2026-11-29-lethal-trifecta-check/requirements.md)` link to the 13.9 row.
- [ ] `CHANGELOG.md`: an entry under `## [Unreleased]`.
- [ ] Settle the open question (Jira trigger without a `jira_issue` input) in requirements, or record it in tech-stack as a known gap.

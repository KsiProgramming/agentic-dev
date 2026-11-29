# Validation: Architect tools

## Done when (from roadmap)

> Architect can introspect building blocks

In checkable terms, a real agent on GitHub Copilot, given only the four `architect.*` tools and a goal:

- reads the repo's stored profile;
- reads the primitive catalog and at least one primitive in full;
- reads the workspace's composites;
- checks a draft with `validate` (graph ops included) until it is valid or it has had three rounds.

Every answer is correct for the workspace it asked about.

## Automated checks

- [ ] **Catalog** (`packages/engine/tests/test_architect_catalog.py`):
  - every primitive is listed in palette order;
  - the catalog matches `schemas/fixtures/architect/primitives.json`, and the fixture fails when stale;
  - the catalog's size stays under the pinned bound;
  - each kind's detail equals its manifest;
  - a spec granting `architect.*` is `unknown_tool`.
- [ ] **Registry:**
  - the server's tool names equal `ARCHITECT_TOOLS`;
  - each one has a `ToolManifest` with the planned legs;
  - none is in `PLATFORM_TOOLS`, `AGENT_TOOLS`, `READ_TOOLS` or `GET /node-types`.
- [ ] **Server** (`packages/tools/tests/test_architect_server.py`, Postgres):
  - every case listed in plan group 3, including workspace isolation for composites and profiles;
  - the op error answer with `op_index`;
  - `validate` never writes a version or an audit entry;
  - the fixed refusal texts;
  - unknown arguments are refused;
  - answers over 256 KB are cut with `truncated`.
- [ ] **What the agent receives** (`packages/worker/tests/test_architect_probe.py`, Copilot fake):
  - the request's tools are exactly the four, with their schemas;
  - the instructions name the order of calls;
  - the goal arrives inside its tags;
  - the tool calls reach the architect server;
  - the JSONL file holds every event.
- [ ] **Lint and types:** `uv run ruff check`, `uv run ruff format --check` and `uv run pyright` are clean for the packages that changed.
- [ ] **Package tests:** `uv run pytest` passes in `packages/engine`, `packages/tools`, `packages/store` and `packages/worker`. Compare with main for the known red tests in memory before blaming the branch. Do not run `packages/sandbox/tests` whole.
- [ ] **Exported schemas:** `scripts/export_workflow_schema.py` leaves the tree clean.
- [ ] **Roadmap:** `scripts/check_roadmap.py` passes.
- [ ] **No web change:** no `web/` change is planned, so `web/` CI stays as on main.

## Manual / demo checks

- [ ] **Local stack:** with the stack up and a repo profiled by a run (9.1's `repo_profile` event shows `built` or `reused`), run:
  ```bash
  cd packages/worker
  uv run python -m agentic_worker.architect_probe \
    --workspace <id> --repo <owner/name> --provider copilot \
    --goal "Audit the Python module and open a PR that fixes its lint findings" \
    --out "$TMPDIR/architect-probe.jsonl"
  ```
  **Expected:**
  - the summary lists the calls `get_repo_profile`, `list_primitives`, `list_primitives {kind}`, `list_custom_nodes`, then one or more `validate` calls, the last one `valid: true` (or three rounds with their issues);
  - it prints tokens, cost and seconds.
- [ ] **Read the JSONL call by call:**
  - every argument is well formed;
  - no answer is truncated except by design;
  - the profile describes the real repo at its SHA;
  - composites are listed only if the workspace has some;
  - the final text names real primitives and tools, and no tool that does not exist.
- [ ] **Isolation:** rerun with `--workspace` set to a second workspace that has no profile and no composites. The profile gets the fixed "no profile" text and the composite list is empty.
- [ ] **No writes:** after the runs, `workflow_versions`, `workflows` and the audit log have no new rows.

## Merge criteria

- [ ] All automated checks above pass in CI.
- [ ] The real Copilot probe run is summarised in the PR:
  - the calls in order, with answer sizes;
  - the model Copilot used, time and cost;
  - what went wrong, if anything, and how it was fixed.
- [ ] tech-stack has the "Architect tools (API contract)" section and its decisions log rows, matching the code, including the settled `validate` argument shape.
- [ ] The roadmap 9.2 row links this plan, and CI marks it done on the PR branch.
- [ ] `CHANGELOG.md` has an `[Unreleased]` entry.
- [ ] A `specs/lessons.md` entry exists if the real run found something the tests did not.
- [ ] No token, connection secret or repo content appears in the probe's console output or in any log line. The JSONL file holds the tool answers by design and is written outside the repo, never committed.

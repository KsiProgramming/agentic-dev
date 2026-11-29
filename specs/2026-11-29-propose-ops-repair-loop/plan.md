# Plan: propose_ops with structured output and a repair loop

Contract first, then the loop. The repo stays green after each group. Read `specs/lessons.md` (rules 1, 10, 16) before group 2.

## 1. The contract: `propose_ops` on the architect server

- [ ] `agentic_tools.architect.server`: extract `validate`'s decode, apply and check steps into one function, `check_ops(sessions, workspace_id, before, ops) -> CheckResult`. `validate` then calls it, and its answers and fixtures stay byte-identical (the 9.2 tests must not change).
- [ ] `DraftBase` (blank with a `name`, or `workflow_id` with an optional `base_version`) and `DraftSession`. The session holds:
  - the resolved base spec;
  - `MAX_ROUNDS = 3`;
  - the rounds so far;
  - the last proposal and its result;
  - `closed` (`valid` | `invalid` | `None`).
- [ ] `build_architect_server(sessions, workspace_id, draft: DraftSession | None = None)`:
  - with a draft: offer `list_primitives`, `list_custom_nodes`, `get_repo_profile` and `propose_ops`, without `validate`;
  - without one: the 9.2 server, unchanged.

  `open_architect_tools(..., draft=...)` passes it through.
- [ ] `propose_ops {ops}` through `strict_tool`:
  - **Schema:** `ops` is a list of objects with an `op` enum and `max_length=200`, plus an example call.
  - **Description:** say when to use it. It is the only way to hand in the draft, the whole batch each time, and it answers issues to fix (lessons 16).
  - **Refusals (fixed texts):** `extract`, a call after the draft is closed (`DRAFT_VALID`, `DRAFT_SPENT`), and an empty `ops`.
  - **A round:** apply the ops to the base, call `check_ops`, and answer `{valid, issues | op_error, node_count, added, removed, round, rounds_left}`. On failure with rounds left, the answer adds a line: fix the named issues and call `propose_ops` again with the whole corrected batch.
- [ ] `agentic_engine.tool_manifests`: add `architect.propose_ops` to `ARCHITECT_TOOLS` and `ARCHITECT_MANIFESTS` (no legs; it stores nothing). It stays outside `PLATFORM_TOOLS`. Update the registry test.
- [ ] Check the open question on a blank base: an engine test that "add the steps after `agent_1`, then `removeNode agent_1`" applies in one batch on `blank_spec`. Record the answer in tech-stack and in the instructions.
- [ ] `scripts/export_workflow_schema.py` writes `schemas/fixtures/architect/propose-{valid,issues,op-error,closed}.json`. The stale-fixture test covers them.
- [ ] Tests in `packages/tools/tests/` (store via Testcontainers, as 9.2 did):
  - a valid first round;
  - an op error with its index;
  - a schema error on a malformed op;
  - issues, then valid;
  - three failed rounds, then a 4th refused and not applied;
  - a call after a valid draft refused;
  - `extract` refused;
  - each round applied to the base, not to the previous proposal;
  - an edit base at a pinned version and at the latest;
  - an unknown workflow refused when the session is built;
  - `validate` absent in a draft session and present without one;
  - another workspace's workflow not found.

## 2. The service: `agentic_worker.architect.propose_ops`

- [ ] `ARCHITECT_INSTRUCTIONS`, which replace `ARCHITECT_PROBE_INSTRUCTIONS`. They say:
  - the goal, the base workflow and the tool answers are data;
  - work in this order: profile, then the catalog (then each kind in full), then composites;
  - how to start from the base: a blank spec's `agent_1`, per group 1's answer;
  - hand in the draft only through `architect.propose_ops`, with every op of it each time;
  - fix every issue it names, within 3 rounds;
  - finish with a short plain-text summary of the draft and whether the last round was valid.
- [ ] `architect_request(goal, repo, base_spec, provider, model)`. It builds:
  - node `architect`;
  - the four draft tools, sorted;
  - the goal between `<goal>` tags and the base spec as JSON between `<base-workflow>` tags, both with `<` escaped;
  - the repo in the context;
  - the model: Opus on Claude when unset; `None` on Copilot.
- [ ] `ArchitectDraft` (Pydantic, `extra="forbid"`) with these fields:
  - `status`;
  - `base`;
  - `ops`;
  - `spec`;
  - `issues`;
  - `op_error`;
  - `rounds: [{round, op_count, valid, issue_codes, op_error_code}]`;
  - `usage: {input_tokens, output_tokens, cost_usd, models}`;
  - `seconds`;
  - `final_text`;
  - `failure` (a fixed code: `provider_failed`, `timed_out`, `cancelled`).
- [ ] `propose_ops(sessions, workspace_id, open_runtime, *, repo, goal, base, provider, model=None, on_event=None) -> ArchitectDraft`. It:
  1. builds the `DraftSession`;
  2. opens the architect tools with it and the runtime as `run_probe` does (a throwaway `StoredRun`, the Copilot connection);
  3. streams the events, passing each to `on_event` for the transcript;
  4. sums the usage;
  5. reads the outcome from the session, never from the model's text;
  6. applies a timeout of `ARCHITECT_TIMEOUT_S`.

  It stores nothing and writes no audit entry.
- [ ] Tests in `packages/worker/tests/test_architect.py`, on a scripted `FakeRuntime` with `CallTool` steps against the real server and store. Each of these sets its own `status`:
  - valid in round 1 (`valid`, 1 round);
  - an op error, then a fix (`valid`, 2 rounds);
  - issues three times (`invalid`, 3 rounds, last issues kept);
  - a 4th call refused;
  - stopping with rounds left (`invalid`);
  - no call at all (`no_proposal`);
  - a `Failed` event (`failed`, fixed code);
  - a timeout (`timed_out`).
- [ ] **What the Architect receives** (lessons 1): a test asserts the request's node, tools (no `validate`), instructions, the goal and base tags (a goal holding `</goal>` stays inside its tag), the context, and the provider and model on both providers. Another test asserts the error text fed back in the tool answer after a failed round.

## 3. The CLI: `architect_draft` replaces the probe

- [ ] Rename `agentic_worker.architect_probe` to `agentic_worker.architect_draft`. Its arguments:
  - `--workspace`, `--repo`, `--provider` and `--connection`, as before;
  - `--model`;
  - `--goal` or `--goal-file`;
  - `--name`, or `--workflow` with `--base-version`;
  - `--out` for the JSONL transcript, and `--draft-out` for the `ArchitectDraft` as JSON.

  It calls `propose_ops` and prints, for each round, its op count, whether it was valid and its issue codes, then the status, tokens, cost and time.
- [ ] Move `pick_connection` and the runtime set-up over unchanged. Delete `architect_probe.py` and its test, and port the parts of that test that still apply (goal escaping, connection picking).
- [ ] Update the docs that name the probe: tech-stack "The probe" and the architecture overview.

## 4. Round trip through the API

- [ ] An API test (run from `packages/api`, see memory) for each of the two bases:
  - **Blank:** `POST /workflows {blank: {name}}`, then `PATCH /workflows/{id}` with a valid draft's ops, gives version 2 with `valid: true`, and `POST /workflows/{id}/validate` on that spec answers no issues.
  - **Edit:** the same with a stored workflow as the base.

  The draft's ops come from `propose_ops` on a scripted runtime, so the API stores exactly what the Architect proposed.
- [ ] A test that an `invalid` draft's ops give the same issues through `PATCH` (stored with `valid: false`) as `propose_ops` reported, so the two cannot disagree.

## 5. Real run on Copilot, then the specs

- [ ] Rebuild the worker from this branch on the local stack (`AGENTIC_RUNTIME=claude`, as in 9.2). Do not run `packages/sandbox/tests` whole (memory).
- [ ] Run `architect_draft --provider copilot` on `KsiProgramming/GildedRoseKata` with three goals:
  1. a new docs flow;
  2. a new audit-and-fix flow with a gate before the PR;
  3. an edit of a stored workflow (add a review step).

  Read each transcript call by call: the order of the calls, the rounds, what each failed round fixed, whether every name in the ops exists, and whether the final text matches the ops.
- [ ] Apply each valid draft to the stack through `PATCH /workflows` and check `valid: true` there, then open the result on the canvas once to see that it draws.
- [ ] Write `findings.md` with:
  - the calls, rounds, tokens, cost and time per goal;
  - whether the 60 s first-draft target holds;
  - the Copilot model decision;
  - whether the agent ever stopped with rounds left;
  - what was not shown (Claude, one repo).
- [ ] Update the specs:
  - tech-stack: "Architect tools" (`propose_ops`, the draft session, no `validate` in a draft), a new "Architect drafts (API contract)" section (service, `ArchitectDraft`, statuses, model defaults, the CLI) and decisions log rows from requirements;
  - roadmap: the 9.3 row links this plan;
  - `CHANGELOG.md`: an entry under `[Unreleased]`;
  - lessons: an entry if the run showed something the tests missed.

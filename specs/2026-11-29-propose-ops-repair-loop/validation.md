# Validation: propose_ops with structured output and a repair loop

## Done when (from roadmap)
> Draft validates or returns errors after 3 rounds

Checkable form:

- A goal ends with an `ArchitectDraft` whose `status` is `valid`, with ops that apply to the base and pass the workspace's validator.
- Otherwise it ends `invalid` after at most 3 rounds, with the last round's issues or op error.
- A 4th proposal is never applied.

## Automated checks

- [ ] **Contract** (`packages/tools/tests`):
  - `propose_ops` answers in the shapes pinned by `schemas/fixtures/architect/propose-*.json`: valid, issues, op error and closed;
  - the fixtures are not stale;
  - `validate`'s 9.2 answers and fixtures are unchanged after the shared `check_ops` refactor.
- [ ] **Rounds:**
  - valid in round 1;
  - an op error with its `op_index`;
  - a malformed op gives `code: "schema"`;
  - issues, then valid;
  - three failures, then a 4th call refused and not applied;
  - a call after a valid draft refused;
  - `extract` refused;
  - each round applied to the base, not to the previous proposal.
- [ ] **Session isolation:**
  - the base is set by the caller, and no tool argument changes it;
  - another workspace's workflow is not found;
  - `validate` is absent from a draft session and present without one.
- [ ] **Registry:** `architect.propose_ops` is in `ARCHITECT_TOOLS` and `ARCHITECT_MANIFESTS`, not in `PLATFORM_TOOLS`. A spec that grants it is `unknown_tool`.
- [ ] **Blank base:** an engine test shows "add the steps, then remove `agent_1`" applies in one batch on `blank_spec`, or the fallback is recorded.
- [ ] **Service** (`packages/worker/tests/test_architect.py`, scripted `FakeRuntime` against the real server and store). Each case gives the right `status`, `rounds` and `usage`, and the outcome is read from the session, not the agent's text:
  - `valid` after 1 round;
  - `valid` after 2 rounds;
  - `invalid` after 3 rounds;
  - `invalid` when the agent stops early;
  - `no_proposal`;
  - `failed` (`provider_failed`, `timed_out`, `cancelled`).
- [ ] **What the Architect receives** (lessons 1):
  - its node, its four draft tools (no `validate`) and its instructions;
  - the goal inside `<goal>`, with a `</goal>` in it escaped;
  - the base spec inside `<base-workflow>`;
  - the repo in the context;
  - the provider and model (Opus on Claude, the default on Copilot);
  - the error text returned after a failed round.
- [ ] **Round trip** (`packages/api`):
  - a valid draft's ops `PATCH`ed onto a blank workflow and onto a stored one give a version with `valid: true`, and `POST /workflows/{id}/validate` agrees;
  - an invalid draft's ops give the same issues through `PATCH` as `propose_ops` reported.
- [ ] **CLI:** `architect_draft` keeps the probe's goal escaping and connection picking, and writes both the transcript and the draft JSON.
- [ ] **Checks:** `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`, and the tools, worker, engine and api test suites, all green in CI (compared with main's known red tests, see memory).

## Manual / demo checks

- [ ] On the local stack (worker rebuilt from this branch), run three goals against `KsiProgramming/GildedRoseKata` with the person's Copilot connection:

  ```
  docker compose exec worker uv run python -m agentic_worker.architect_draft \
    --workspace <id> --repo KsiProgramming/GildedRoseKata --provider copilot \
    --name "Docs" --goal "..." --out /tmp/draft-1.jsonl --draft-out /tmp/draft-1.json
  ```

  The goals are: a new docs flow, a new audit-and-fix flow with a gate before the PR, and an edit of a stored workflow (`--workflow <id>`).

  Expected: each ends `valid` within 3 rounds, or `invalid` with readable issues. The printed rounds match the transcript.
- [ ] Read each transcript call by call:
  - the profile and catalog come first;
  - drafts are handed in only through `propose_ops`;
  - each failed round's issues are fixed in the next;
  - every primitive, tool and composite named in the ops exists;
  - the final text matches the ops and the last round's result.
- [ ] Apply each valid draft through `PATCH /workflows/{id}` on the stack and check `valid: true`, then open the version on the canvas and check that it draws.
- [ ] `findings.md` records:
  - calls, rounds, tokens, cost and time per goal, against the 60 s first-draft target;
  - the Copilot model decision;
  - whether the agent stopped with rounds left;
  - what was not shown (Claude, one repo).

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] The real Copilot run has been read call by call, and `findings.md` is committed. The PR says that the transcript stands in for the console's Activity tab because there is no run before 9.4, and that Claude was not run.
- [ ] tech-stack is updated: "Architect tools" with `propose_ops` and the draft session; "Architect drafts (API contract)"; the probe's line replaced by `architect_draft`; decisions log rows.
- [ ] The roadmap's 9.3 row links this plan. A `CHANGELOG.md` entry is under `[Unreleased]`. A lessons entry is added if the run showed what tests missed.
- [ ] No transcript or draft JSON is committed: they hold tool answers and repo content. No secret or token appears in any output.

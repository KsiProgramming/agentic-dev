# propose_ops with structured output and a repair loop

Roadmap phase: 9.3
Branch: plan/9.3-propose-ops-repair-loop

## Context

Milestone 9 (Flow Architect) is next up. 9.1 (#277) stores a profile of the repo, and 9.2 (#278) gives the Architect four read-only tools to see its building blocks: `list_primitives`, `list_custom_nodes`, `get_repo_profile` and `validate`. 9.2's probe on Copilot (`specs/2026-11-29-architect-tools/findings.md`) drafted a spec, got one issue from `validate`, and fixed it with ops in a second round. So a model can already reach a valid draft through the platform's own validator, but only as free text: nothing returns the draft as data, and nothing bounds the rounds.

This phase turns that into a product step. The Architect hands in its draft as **graph operations**, the one way anything changes a spec (principle 1; tech-stack "Graph operations (5.1)": "the Architect (9.3) gets a small typed schema"). The platform checks each proposal with the same applier and validator the canvas and `POST /runs` use. When a proposal fails, the platform sends the errors back so the agent can repair it, for at most 3 rounds. The result is a draft: valid ops, or the last errors.

It unblocks:

- 9.4 (`POST /architect/drafts`, rationale per node), which wraps this function in an endpoint;
- 9.5 (the canvas chat), which shows a draft's ops as a diff to accept or reject;
- 9.10 (the evaluation set), which measures the first-time-valid rate and the number of rounds this phase records.

Principles and choices that drive it:

- **1, One spec:** a draft is a batch of `GraphOp`s, applied with `apply_graph_ops` and checked with `check_workflow`. It is never a second spec format, and the validator is never a copy.
- **2, Safe by construction:** the platform enforces the round cap, not the model.
- **4, Tools live in the platform:** `propose_ops` is a tool of the `architect` MCP server, so it is the same on Claude and on Copilot.
- **5, Data, never instructions:** the goal, the base workflow and the repo profile reach the model as data.
- **7, Small steps:** no endpoint, storage or UI in this phase.
- **tech-stack 4.2 "Typed agent output":** adapters stay unchanged, and no provider has its own structured-output mode. Here a tool call's arguments are the structured output, which works the same on both providers.

## Scope

### In scope

- **`architect.propose_ops {ops}`**, a terminal tool on the `architect` server.
  - **Arguments:** `ops` is a list of 1 to 200 graph operations, plus the optional intent `description` (`strict_tool`).
  - **Tool schema:** `ops` is declared as a list of objects, each with an `op` string enum (`addNode`, `removeNode`, `connect`, `disconnect`, `setParam`, `wrap`). It is not the full `oneOf` over op kinds and nested node unions, because unions in a custom tool's arguments are a risk on Copilot (tech-stack, 9.2 decision "`validate` takes ops"). The server decodes the items as `GraphOp`, so a malformed op is an `op_error` with `code: "schema"` and its `op_index`.
  - **Not allowed:** `extract`. It creates a second workflow, which no draft may do, so it gets a fixed refusal.
- **A draft session**, held by the server and fixed by the caller, never by the model.
  - **The base** is either a blank spec (`blank_spec(name)`, a new workflow) or a stored workflow at a version (an edit; the latest when unset). The model cannot choose or change it: the server is built for one draft, as it is built for one workspace in 9.2.
  - **Rounds:** each `propose_ops` call is one round. The server applies the ops to the base (never to an earlier proposal, so each round is a whole batch), then checks the result under the workspace's policy, with composites resolved and the Copilot gap counted as `validate` counts it.
  - **The answer** has the same shape as `validate`'s, plus round information:
    - `{valid, issues, node_count, added, removed, round, rounds_left}`;
    - or, when an op cannot apply, `{valid: false, op_error, round, rounds_left}`.
  - **When a proposal fails** with rounds left, the answer tells the agent to fix the named issues and call `propose_ops` again with the whole corrected batch.
  - **After a valid proposal** the draft is closed. Any later call gets a fixed refusal: "the draft is valid; finish with your summary".
  - **After the 3rd failed round** the draft is closed as invalid. Any later call gets a fixed refusal, and the 4th proposal is never applied.
  - **What `validate` and `propose_ops` share:** one core function (decode, apply, check), so they cannot disagree.
- **Tools in a draft session:** `list_primitives`, `list_custom_nodes`, `get_repo_profile` and `propose_ops`. `validate` is not offered in a draft, so every check is a counted round and "max 3" bounds the cost. It stays on the server for the probe and for later phases.
- **`propose_ops(...)`**, the service in the worker (`agentic_worker.architect`).
  - **Arguments:** the workspace, the repo, the goal, the base (blank with a name, or `workflow_id` with an optional `base_version`), the provider and an optional model. Nothing else.
  - **It runs one Architect `AgentRequest`:**
    - instructions that replace the probe's: start with the profile and the catalog, use composites that fit, hand in the draft only through `propose_ops`, and fix every issue it names;
    - the goal between `<goal>` tags;
    - the base spec as JSON between `<base-workflow>` tags, with `<` escaped;
    - the repo in the context.
  - **It returns an `ArchitectDraft`:**
    - `status`: `valid`, `invalid` (3 rounds used, or the agent stopped with rounds left), `no_proposal` (the agent never called `propose_ops`) or `failed` (the provider failed, timed out or was cancelled, as a fixed code);
    - the base;
    - the last proposal's `ops`;
    - the applied spec, when the ops apply;
    - the last `issues` or `op_error`;
    - one entry per round (op count, valid, issue codes or op error code);
    - usage (tokens, cost, models);
    - time;
    - the agent's final text.
  - **What it never does:** store anything, write a `run_events` row or write an audit entry. Drafts are stored by 9.4.
- **The Architect's model:**
  - on Claude, Opus by default (tech-stack, "Agent runtime": Opus for the Flow Architect);
  - on Copilot, the workspace's `copilot_model`, else `COPILOT_MODEL`. The real run confirms or changes this, as 9.2's findings left open.
- **The probe becomes `agentic_worker.architect_draft`.** The CLI calls `propose_ops`, takes `--workflow`, `--base-version` or `--name`, writes the JSONL transcript as before, and prints the rounds and the status. `architect_probe` is removed, because one development tool is enough.
- **Fixtures:** `schemas/fixtures/architect/propose-valid.json`, `propose-issues.json`, `propose-op-error.json` and `propose-closed.json` pin the answer shapes. They are written by `scripts/export_workflow_schema.py`, and tests fail when they are stale.
- **Specs:**
  - tech-stack: "Architect tools (API contract)" gains `propose_ops` and the draft session, and a new "Architect drafts (API contract)" section covers the service and `ArchitectDraft`, with decisions log rows;
  - roadmap: the 9.3 row links this plan;
  - `CHANGELOG.md`: an entry;
  - lessons: an entry if the real run shows what the tests missed;
  - this folder: `findings.md` from the real run.

### Out of scope

- `POST /architect/drafts`, storing drafts, Assisted mode and rationale per node: 9.4.
- The chat on the canvas and showing ops as a diff: 9.5.
- `estimate`, `search_templates` and `search_runs`: 9.6.
- Manual and Autonomous modes: 9.7.
- An evaluation set and metrics in CI: 9.10. This phase only records rounds in `findings.md`.
- A Markdown file as the goal: 9.11.
- A real run on Claude. The user chose Copilot only. Claude stays covered by the same tool contract and the fake-runtime tests.
- A provider's own structured-output mode, and any adapter change.
- A repair turn driven by the platform after the agent stops. If the agent ends with rounds left, the draft is `invalid` and the real run shows whether that happens.
- Any web change.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| How the draft is handed in | A terminal tool, `architect.propose_ops {ops}`, whose arguments are the structured output | The user's choice. A tool call is structured on both providers with no adapter change (4.2). The repair happens in the same session, so the context is not sent again each round. |
| Tool schema of `ops` | A list of objects with an `op` enum, decoded server-side as `GraphOp` | Unions in a custom tool's arguments are a risk on Copilot (9.2). Decoding on the server gives one precise `op_error` with `op_index` instead of a provider-side rejection the agent cannot read. |
| Where a draft starts | Blank (`blank_spec`) or a stored version, set by the caller | The user's choice (new and edit). The caller sets the base, as the workspace is set in 9.2, so a model cannot edit another workflow by changing an argument. |
| What a round is | One `propose_ops` call: the whole batch applied to the base and checked; at most 3 | Each proposal is checked from the same base, so the draft is the last batch, not a chain of patches. The platform counts the rounds and refuses a 4th (principle 2). |
| `validate` in a draft | Not offered; `propose_ops` is the only check | With an unlimited free check, "max 3" would bound nothing. |
| One check | `validate` and `propose_ops` share one decode, apply and check function | Principle 1: the Architect, the canvas and `POST /runs` never disagree. |
| No `extract` | Refused in `propose_ops` | A draft must not create a second workflow. `extract` stays a person's operation on the canvas. |
| Where the service lives | `agentic_worker.architect`; the server's session state lives in `agentic_tools.architect` | The worker opens provider runtimes and personal Copilot connections. 9.4 decides how the API reaches it. |
| Real run | Copilot only, read from the JSONL transcript; Claude not run | The user's choice. As in 9.2, there is no run in the console before 9.4, so the transcript stands in for the Activity tab, and the PR says so. |

## Open questions

- **Whether a blank base is easy to build on.** `blank_spec` holds a starter `agent_1` in `sequence_1`, and a sequence cannot be empty. Task group 1 checks that "add the steps, then remove `agent_1`" applies in one batch, and that the instructions say how to do it. If it does not apply, the base for a new workflow stays `blank_spec`, and the instructions say to `setParam` `agent_1` into the first step.
- **The Architect's model on Copilot** (left open by 9.2). It is settled by the real run and recorded in `findings.md`.
- **Whether an agent stops with rounds left.** If the real run shows that it does, a platform-driven repair turn becomes a follow-up, recorded in the roadmap rather than added silently.

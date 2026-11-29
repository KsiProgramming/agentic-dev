# POST /architect/drafts: Assisted mode, rationale per node

Roadmap phase: 9.4
Branch: plan/9.4-architect-drafts-endpoint

## Context

Milestone 9 (Flow Architect) is next up. 9.1 (#277) stores a profile of the repo. 9.2 (#278) gives the Architect its read-only tools. 9.3 (#279) runs it as a service, `agentic_worker.architect.propose_ops`: it hands in a draft as graph operations through `architect.propose_ops`, and the platform checks it with the one validator, for at most 3 rounds. In 9.3's real Copilot run (`specs/2026-11-29-propose-ops-repair-loop/findings.md`), all three goals reached a valid draft in 13 to 54 s. But the only way to reach it is a CLI inside the worker container, nothing is stored, and a node does not say why it is there.

This phase makes the Architect a product feature: **AC-4, first half** ("From a plain-language goal, the Architect returns a draft that validates"; `docs/product/product-spec.md` §12). A person describes a goal. The platform drafts a workflow in the background and stores the draft. The person reads each node with its reason and accepts the draft as a workflow. That is **Assisted mode** (product spec §5.1: "Architect drafts; user edits on canvas or in chat"). Nothing runs and no workflow changes until a person accepts.

It depends on 9.1–9.3 (done), 5.1 (graph operations and versions), 8.3 (provider selection, personal Copilot connections) and 12.1 (Postgres as the queue's source of truth). It unblocks:

- 9.5 (chat docked to the canvas, ops shown as a diff), which adds `POST /architect/drafts/{id}/messages` on top of a stored draft and shows the rationale on hover;
- 9.6 (estimate, retrieval), which adds to the draft;
- 9.7 (Manual and Autonomous modes), which adds values to this phase's `mode`;
- 9.10 (evaluation set), which reads stored drafts' rounds.

Principles and choices that drive it:

- **1, One spec:** accepting a draft applies its ops through the same store code as `POST /workflows` and `PATCH /workflows/{id}`. The new version keeps the ops and their base (tech-stack decision "Versions keep their ops (5.1)"). The rationale is a field of the spec, not a second document beside it.
- **2, Safe by construction:** the platform counts rounds, requires a rationale and refuses a stale base (`409`, decision "Version concurrency (5.1)"). The model enforces none of these.
- **3, Humans approve:** Assisted mode never runs a draft or saves a workflow on its own.
- **5, Data, never instructions:** the goal, the repo profile and the rationale are text. The page renders them as text (CLAUDE.md rule 11), and the engine never puts a rationale into what an agent receives.
- **6, Transparency:** a draft's agent events are kept append-only and shown on its page, with its cost.
- **9, Nothing is lost:** a draft is a row in Postgres. A draft whose worker dies is picked up again.
- **tech-stack "Architect drafts (API contract)"**, which says "9.4 decides how the API reaches it": the answer is a queued worker job.

## Scope

### In scope

- **Rationale in the spec.** Every node kind gets an optional `rationale` (one line, at most 200 characters, plain text) through a shared node base. The engine, the validator and the run ignore it, and it never reaches an `AgentRequest` (a test pins this). The side panel (5.4) shows it and lets a person edit it, because the panel is built from the JSON Schema. The exported JSON Schema and its fixtures are updated, and older specs without it still validate.
- **A rationale is required in a draft.** In a draft session, every node the batch adds (an `addNode` node and the children it holds, and the container a `wrap` makes) must carry a non-empty `rationale`. Each node without one adds a `missing_rationale` issue naming it to `propose_ops`'s answer, so the round fails and the agent repairs it. `validate` and `POST /runs` do not require it: a node a person drew needs no reason. The check sits in `check_ops` behind a draft-only flag, so `validate` and `propose_ops` still share one function. `OPS_REFERENCE` and `ARCHITECT_INSTRUCTIONS` say how to write it: why this node serves the goal, for the person reviewing (lessons 17).
- **Stored drafts.** Two new tables:
  - `architect_drafts`: workspace, goal, repo, base (`name`, or `workflow_id` with the resolved `base_version`), `mode` (`assisted` only), provider, model, Copilot connection, status, failure, the 9.3 `ArchitectDraft` result (ops, spec, issues or op error, rounds, usage, final text), times (`created_at`, `started_at`, `finished_at`), lease and attempt, `cancel_requested_at`, and once accepted `accepted_workflow_id` and `accepted_version`;
  - `architect_draft_events`: the draft's agent events, append-only and ordered.
  - **Statuses:** `queued`, then `running`, then one of `valid`, `invalid`, `no_proposal` or `failed`. `failure` is one of 9.3's fixed codes (`provider_failed`, `timed_out`, `cancelled`) or `worker_lost`.
- **A queued worker job.**
  - **Queueing:** `POST` stores a `queued` draft and pushes its id to a Redis key of its own (`architect:queue`). The worker waits on the run queue and this key together, claims a draft with a lease and runs 9.3's `propose_ops`.
  - **While it runs:** the worker writes each event as it arrives and each round as its `propose_ops` answer comes back, so a poll shows progress.
  - **Recovery:** Postgres is the source of truth, as in 12.1. The sweep pushes a draft `queued` with no lease again. A `running` draft whose lease lapsed starts again from the beginning on its second attempt, and fails with `worker_lost` after that. A draft has no checkpoint; it costs cents.
  - **Cancel:** a cancel reaches the worker the way a run's does (checked every `CANCEL_POLL_S`), and the draft ends as `failed` with `cancelled`.
- **API** (`agentic_api.architect`), with every route scoped to the caller's workspace; another workspace's draft is `404`:
  - `POST /architect/drafts`: body `{goal, repo, base: {name} | {workflow_id, base_version?}, mode?: "assisted", provider?, model?, copilot_connection_id?}`. It returns `202` with the queued draft.
    - **Provider:** when unset, it is chosen as 8.3 chooses one for a workspace. Copilot needs `copilot_connection_id`, checked as `POST /runs` checks it.
    - **`422`, with codes:** an empty or over-long goal (at most 4,000 characters), a repo the workspace cannot reach, an unknown workflow or version, a Copilot draft with no connection.
  - `GET /architect/drafts/{id}`: the draft with its result and accepted target.
  - `GET /architect/drafts/{id}/events`: its events in order.
  - `GET /architect/drafts`: newest first, cursor-paginated like `GET /runs`, compact rows (goal, repo, status, cost, created, accepted).
  - `POST /architect/drafts/{id}/cancel`: `202` while it is `queued` or `running`, `409` once it has finished.
  - `POST /architect/drafts/{id}/accept {name?}`:
    - **Who can accept:** only a `valid` draft that has not been accepted yet (`409 draft_not_valid` or `409 draft_already_accepted` otherwise).
    - **Check first:** the ops are checked again with `check_ops` before anything is stored, and `409 draft_no_longer_valid` returns the issues (for example, a composite was unpublished since).
    - **A new base** creates the workflow (its name from `name`, else the draft's `base.name`) and a version made of the draft's ops.
    - **An edit base** applies the ops as `PATCH` does, on the draft's `base_version`. `409` means the workflow moved on, and the draft stays unaccepted.
    - **What it returns and records:** `{workflow_id, version}`, plus the audit entries `PATCH` and `POST /workflows` already write, with the draft's id.
- **Web, minimal:**
  - **Start screen:** a "Describe a goal" card beside "Blank canvas" (5.8). It opens a sheet with the goal, the repo (the existing combobox), "New workflow" with a name or "Change a workflow" with a workflow picker, and the provider (with the Copilot connection where needed). Submitting opens the draft's page.
  - **Draft page `/workflows/drafts/[id]`:**
    - a `PageHeader` with the goal as its title, and the status through `StatusBadge` (draft statuses mapped to its variants with icon and label);
    - a `StatStrip` (rounds, `Duration`, `TokenCount`, `Money`);
    - while it is queued or running: a poll and Cancel;
    - once it is finished: each node of the draft with its kind and rationale, the last issues or op error if it is not valid, the final text as sanitised Markdown, an Activity list of its events, and "Create workflow", which accepts it and opens the canvas;
    - `LoadingState`, `EmptyState` and `ErrorState`.
  - **Workflows page:** a "Drafts" list (compact rows, newest first).
- **Real run:** a Copilot draft through the endpoint and the page, read step by step on the page's Activity list, with the results in `findings.md` in this folder.
- **Specs:**
  - tech-stack: "Architect drafts (API contract)" gains the endpoints, tables, queue and recovery; the spec's `rationale`; the UI design system gains the draft page; decisions log rows;
  - roadmap: the 9.4 row links this plan;
  - `CHANGELOG.md`: an entry;
  - lessons: an entry if the real run shows what the tests missed.

### Out of scope

- The chat, `POST /architect/drafts/{id}/messages`, ops shown as a diff on the canvas, accept some or reject, and the rationale on hover on the canvas: 9.5.
- `estimate`, `search_templates` and `search_runs`: 9.6. There is no cost or time estimate on the draft yet, only what the draft itself cost.
- Manual and Autonomous modes: 9.7. `mode` takes only `assisted`.
- Runtime adaptation, learning and templates from drafts, and the evaluation set: 9.8, 9.9, 9.10.
- A Markdown file as the goal: 9.11. The goal is typed text.
- Building a repo profile when none is stored. The Architect drafts without one, as 9.3 does (see Open questions).
- A budget for drafts. Their cost is recorded and shown, but no cap applies to it (mission: budget is optional; it is not a run's).
- SSE for drafts: the page polls.
- A real run on Claude. The user chose Copilot only, as in 9.3. Claude stays covered by the same tool contract and the fake-runtime tests.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| How the API reaches the Architect | A queued worker job: a `queued` row in Postgres, its id on `architect:queue`, claimed with a lease | The user's choice. The worker already opens provider runtimes and personal Copilot connections. A draft takes up to 600 s, too long for a request. Postgres as the source of truth gives 12.1's recovery (principle 9). Alternatives: a run of a hidden architect workflow (it would make architect tools grantable to a node, against 9.2's "not workflow tools"), or running in the API (provider credentials in the API, and lost on restart). |
| Where the rationale lives | An optional `rationale` field on every node of the spec | The user's choice. The reason stays with the node after it is accepted, in versions, in the side panel and for 9.5's hover, and it is set by the same graph operations (principle 1). The alternative, a map on the draft keyed by node id, would be lost once accepted. |
| When a rationale is required | On every node a draft adds, as a `missing_rationale` issue that uses a round; never outside a draft | "Rationale per node" is enforced by the platform, not hoped for (principle 2). A person's own nodes need none. |
| The rationale never reaches an agent | The engine ignores it; a test pins it out of every `AgentRequest` | It is written by the Architect from repo content; it explains the flow to people and must not steer a run (principle 5). |
| Assisted mode | `mode: "assisted"` only; a draft is stored and never run or saved as a workflow until a person accepts it | Product spec §5.1. The field is there so 9.7 adds values without changing the shape. |
| Accept | A separate `POST /architect/drafts/{id}/accept` that checks again, then applies through the store's workflow code | The user's choice. The draft records what it became, and a stale base is a `409` as on the canvas (5.1). |
| A lost worker | The draft starts again from scratch once, then fails with `worker_lost` | A draft has no checkpoint and costs cents. One retry covers a restart without a loop. |
| Events kept and shown | `architect_draft_events`, append-only, shown on the draft page's Activity list | Principle 6, and lessons rule 1: 9.2 and 9.3 were read from JSONL because there was no page. This phase's real run is read on the page. |
| Web | A minimal draft page and a "Describe a goal" sheet; the chat and the diff wait for 9.5 | The user's choice. AC-4's first half is shown in the product, not only with `curl`. |
| Real run | Copilot only, through the endpoint and the page | The user's choice, as in 9.3. |

## Open questions

- **Drafting with no profile.** If the repo has no stored profile, the Architect drafts without one. The real run shows whether those drafts are worse. If they are, building a profile before drafting becomes a follow-up in the roadmap, not added silently.
- **How draft statuses map to `StatusBadge`.** For example, whether `invalid` and `no_proposal` read as failed or as their own label with the failed variant. This is settled against `design-language.md` while the page is built, and the mapping is recorded in tech-stack.
- **Whether the Activity list reuses the run console's work blocks (11.8).** It does if their component takes events as data. If not, a plain ordered list ships, and reuse is a follow-up.

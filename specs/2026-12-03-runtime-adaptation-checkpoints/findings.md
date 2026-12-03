# Findings: Runtime adaptation at checkpoints

## Spike: what resumes in place on a changed spec (plan group 1)

Run on LangGraph's `InMemorySaver` with the checkpoint serde the Postgres saver uses, on the fake runtime (`packages/engine/tests/test_adapt_checkpoints.py`). Both savers implement the same `BaseCheckpointSaver` contract, so the result is expected to hold on Postgres; it was **not** run against a Testcontainers Postgres here.

How a run is paused decides what can change, because LangGraph resumes a thread by the node the checkpoint is waiting at, not by the graph:

- **`step_failed`** raises from the failed step before its update is saved (as a breaker pause does), so the checkpoint is the one before the step and the pending node is the step.
- **`reviewer_rejected` and `plan_off_estimate`** add an interrupt node (`<loop>.adapt`, `<orchestrator>.adapt`) after the loop's check and after the orchestrator's plan. The checkpoint is after the check or the plan, and the pending node is that interrupt node.

The recompiled graph of the new revision resumes from the same thread as long as the pending node exists in it.

| Change | In place? | Why |
|---|---|---|
| `setParam` on the failed step, an open node or a node after it | Yes | The step runs again from its start on the new parameters; completed steps are not run again. |
| `addNode` after the paused step (or after the loop, the orchestrator) | Yes | New nodes are wired from the pending node onwards. |
| `removeNode`, `connect`, `disconnect` on nodes that have not started | Yes | The graph past the pending node is rebuilt from the revision. |
| Any change to the body of a loop at its pass boundary | Yes | The loop entry node is compiled from the revision, so the next pass runs the new body. The pass count (`iterations`) and the misses are in the state and are kept. |
| `max_iterations` of the paused loop | Yes, if a pass is left | Lesson 13: it must stay above the passes already run (`not_in_place` otherwise). |
| A change to the orchestrator at its plan | Yes | Unchanged: the plan is kept (state `plans`). Changed: the plan is dropped (`plan_dropped`) and the hub is asked again from the orchestrator's entry node. |
| `addNode`, `connect` or `wrap` **before** the paused step | **No** (`not_in_place`) | The checkpoint already holds the trigger of the pending node (`branch:to:<step>`); a node inserted before it is never reached. |
| `removeNode`, a type change or a `wrap` of the **paused node itself** | **No** (`not_in_place`) | The pending node is gone, or sits under a container whose entry node never ran (`iterations` is missing). |
| A change to a node that already ran | **No** (`adapt_frozen`) | Its output is in the state; changing it would make the history lie. |
| A change to the workflow's `adapt` | **No** (`adapt_frozen`) | The switch and the checkpoints are frozen on the run. |

The rule that `adapt_issues` enforces: the nodes before the paused node in the spec's order must be the same list before and after, and the paused node must keep its type.

### Decisions the spike led to

- **`step_failed` is offered for agent and tool steps of the graph** (not for outward writes, a created repo, a gate or a wait). A container's failure (a map, a parallel, an orchestrator, a subflow) ends in its join node: resuming there would not run the container again from its start, so a failed container is not a checkpoint. The orchestrator is covered by `plan_off_estimate` instead.
- **`plan_off_estimate` is checked at the orchestrator's first plan only**, not at a replan: dropping a replan's plan would also have to rewind the rounds, which a spike case could not make safe.
- A **rejected `step_failed`** does not run the step again: the run ends `failed` with `stopped_at` set, as it would have. The failed step's update was never saved, so the engine writes the end itself.
- A **policy stop, a cancel and a breaker** leave as their own exceptions and never reach a checkpoint. A failure that comes from the `agents_spawned` limit is returned as a failed result, so it is still a `step_failed` checkpoint: a known gap, recorded here.
- `checkpoint_reached` is written by the engine; the Architect, the decision and the revision are the worker's (groups 4 and 5).

## Real run

Run on the dev stack with GitHub Copilot (a personal connection), `adapt_runs` on, on a public repo, with budget $2. The workflow was a tool step `repo.read_file` of a missing path, then an agent that summarises the repo.

- **Accepted:** the tool step failed, the engine paused it (`checkpoint_reached`, `step_failed`), and the Architect (Copilot, 269 tokens out, about $0.009, a run-level `usage` event) proposed one `setParam args.path = README.md` with a plain summary. `args.path` is not in `AUTO_PARAMS`, so the platform classed it `structural` and the run waited (`Needs approval`). Accepting posted `approve`; the run resumed in the same thread on revision 2 (`adaptation_decided` person, `spec_adapted`), re-ran the step with the new path, and completed: the summariser read the repo and wrote three sentences. `GET /runs/{id}/spec-revisions` returned both revisions, revision 1 unchanged.
- **Rejected:** the same workflow on a second run, `reject` at the gate: `adaptation_decided` `rejected`, the run stayed on revision 1 and ended `failed` at `read_notes`, as it would have without adaptation.
- **UI:** the card (fixed sentence, error, last answer, the Architect's summary as Markdown, the change to tick, Accept all and Reject), the dock, the banner and the Adaptations row were read in the console at 1440 and 375 px, light and dark: no horizontal scroll, and axe (WCAG 2.2 AA) found no violation in the sheet at 375, 768 and 1440 px, both themes.
- **Nothing to fix from the run.** The checkpoint sentence is fixed text and the error shows as text. A proposal that applied on its own (`params`) and a reviewer checkpoint were not exercised on a real provider; the fake-stack tests cover them.

Also verified on the fake stack:

- Engine: the three checkpoint rules, `adapt_issues` (`adapt_frozen`, `not_in_place`), `classify_ops` against `schemas/fixtures/adapt-classify.json`, and in-place resume in the same LangGraph thread.
- Store: append-only revisions (the trigger refuses update and delete), `add_revision` conflict checks.
- Worker: request shape (four tools, data between escaped tags), an automatic param tweak, a structural proposal that waits then is approved or rejected, the cap, no proposal, `not_in_place` repair rounds, and adaptation off.
- API: the gate view, partial acceptance, `422 adaptation_decision_invalid`, `409`, and the revisions route.
- Web: unit tests for the card, dock, Inbox, history rows, settings and audit labels.

Not run: the Playwright e2e suite (it needs the fake runtime on the stack, and the dev stack's worker runs Copilot), and no `adaptation.spec.ts` was written.

Known gaps, also in tech-stack: no run-map diff preview or revision switcher; no cost projector for `plan_off_estimate` (only the task-count rule fires); `plan_off_estimate` fires on the first plan only; `step_failed` only for agent and tool steps; a subflow node cannot be added adaptively (the run's subflow snapshot is frozen at creation).

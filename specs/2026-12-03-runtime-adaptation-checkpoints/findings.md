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

**Not done.** No real run on GitHub Copilot was made while building this phase, so the phase is not yet "done" under the repo's rule (a phase that changes what agents receive needs a real run read step by step in the console). Do it before the PR is merged: turn on `adapt_runs`, run a workflow whose agent step is made to fail, and read the Architect's adaptation request, its answer and the card in the console.

What was verified on the fake stack:

- Engine: the three checkpoint rules, `adapt_issues` (`adapt_frozen`, `not_in_place`), `classify_ops` against `schemas/fixtures/adapt-classify.json`, and in-place resume in the same LangGraph thread.
- Store: append-only revisions (the trigger refuses update and delete), `add_revision` conflict checks.
- Worker: request shape (four tools, data between escaped tags), an automatic param tweak, a structural proposal that waits then is approved or rejected, the cap, no proposal, `not_in_place` repair rounds, and adaptation off.
- API: the gate view, partial acceptance, `422 adaptation_decision_invalid`, `409`, and the revisions route.
- Web: the card, the dock, the Inbox, the history rows, settings and audit labels (unit tests; lint and typecheck green).

Not run: the e2e spec (`adaptation.spec.ts` was not written), the layout screenshots at 375 and 1440 px, and the axe check of the new card.

Known gaps, also in tech-stack: no run-map diff preview or revision switcher; no cost projector for `plan_off_estimate` (only the task-count rule fires); `plan_off_estimate` fires on the first plan only; `step_failed` only for agent and tool steps; a subflow node cannot be added adaptively (the run's subflow snapshot is frozen at creation).

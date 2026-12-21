# Plan: Run record in the repo

The contract comes first, then the push, then the engine, then the API and the web (chosen in the interview). Each group leaves `main` working. Read `specs/lessons.md` before group 3, since it changes the engine and the tools. Rules 21 (event types) and 22 (plan check) apply directly. Never run `packages/sandbox/tests` as a whole folder: run its files one at a time.

## 1. The record contract and its builder

- [ ] `schemas/run-record.v1.json` and `agentic_engine.run_record`: pure Pydantic models (`RunRecord`, `StepRecord`, `GateRecord`, `BranchRecord`, `WriteRecord`, `Prompts`), exported like `write-plan.v1.json`.
- [ ] `build_record(inputs, include_prompts) -> RunRecord`, which is pure. Its inputs come from the run summary, the events, the saved branches with `commit_log`, the approvals with `edit_counts`, the evidence and review events, and `write_checked`.
- [ ] `redact_record`: live secrets, then `agentic_secrets.patterns`, on every string.
- [ ] Caps: 1 MB for `record.json`, 16 KB for each prompt, `truncated` past a cap.
- [ ] `render_summary(record) -> str` writes the readable Markdown. Agent strings go in code spans and are escaped. Size cap 64 KB.
- [ ] Fixtures in `schemas/fixtures/run-record/`: a "Build from a spec file" run with a gate edit, an Audit run, and a run whose input and output hold fake tokens.
- [ ] Tests: schema round-trip, no prompts unless opted in, redaction (the fake tokens end up as `[REDACTED:…]`), caps, escaping of `summary.md`, and active time apart from waiting time.

## 2. The push

- [ ] `agentic_github.record.push_record(remote_url, token, branch, files, message, run_id)`, in a temp dir outside the sandbox:
  - `git fetch --depth=1` the branch, or create an orphan root with `README.md` when it is absent
  - build the tree with plumbing, `commit-tree -p <tip>`, push as a fast-forward
  - on a non-fast-forward, fetch again and retry, up to 3 times
  - if `runs/<id>/record.json` is already on the tip, answer `already_recorded`
  - error codes: `push_refused` (protection or rulesets), `push_failed`, `retries_exhausted`
- [ ] The commit message goes through `agentic_sandbox.provenance.with_trailers` with node `run_record`, and the author is the agent identity.
- [ ] Tests against a local bare repo:
  - the orphan branch's first commit has no parent, and `git merge-base` with `main` fails
  - two pushes run concurrently and both records land
  - a retried call pushes nothing
  - a `pre-receive` hook that refuses the push gives `push_refused`
  - the token appears in no message or log

## 3. Engine: the hidden step, the plan and the optional approval

- [ ] `agentic_runtime.plans`: action `push_record`, the field `WritePlan.optional`, and a `compare` rule that checks only `branch` and `path`. The rest goes in `SHOWN_ONLY` or `pending`. Update `write-plan.v1.json`.
- [ ] Tool `github.pushRunRecord {plan?, expect?}` in `agentic_tools.github.server`. A `RunRecordSource` callback, injected by the worker, builds the record. `plan: true` returns the preview plan and writes nothing.
- [ ] The compiler (`graph/compile.py`): when `run_record.enabled` is frozen on the run and the repo is on GitHub, add a hidden `run_record` step at the end of the root sequence.
  - If `planned_writes` finds no gate that certainly runs before it, also add `run_record.gate` (title "Push the run record?", fixed prompt, `on_reject: end`).
  - At a PR gate the plan is `optional: true`. At `run_record.gate` it is not.
- [ ] Applying the write (`_apply_write`):
  - an optional write that the gate's decision did not list completes with `run_record_skipped` (`not_approved`)
  - the record write's failure is contained (`run_record_failed`), and the step completes
  - success writes `run_record_pushed`
- [ ] The decision carries `approve_writes`. `gate_decided` adds it.
- [ ] Expiry: `expire_gates` resumes a run waiting at `run_record.gate` as a system rejection (`source: expired`). The run ends `completed` and `run_record_skipped` gets `expired`. Every other gate still cancels.
- [ ] The new event types go into `events.py` and the web's `EVENT_TYPES` in the same commit (lessons 21).
- [ ] The provenance section of `github.openPR` adds the record line when the record is planned at the same gate. `fill_for` and the comparison are updated, and the change is tested through the engine's comparison (lessons 22).
- [ ] Engine tests on the fake stack:
  - a PR gate plans both writes
  - approving without `approve_writes` opens the PR and pushes nothing
  - approving with it pushes, and the record holds the PR URL
  - an Audit run gets `run_record.gate`: approve pushes, reject ends `completed`, expiry ends `completed`
  - a push that is refused still ends the run `completed`
  - a restart between the plan and the push pushes once
  - what the record step sends to the tool (lessons 1: assert what is received)

## 4. Store, API and audit

- [ ] Alembic `0059_run_record`: `workspaces.run_record` JSONB (null means off) and `runs.run_record` JSONB (the frozen setting, plus the outcome the event sink fills in). Test upgrade and downgrade on a DB clone, never on the shared dev DB.
- [ ] `run_record` on the workflow spec model, with validation (`invalid_run_record`). Resolve and freeze it in `create_run` and in rerun.
- [ ] `GET`/`PUT /workspaces/{id}/run-record`, with audit `workspace.run_record_changed` (`before`, `after`).
- [ ] `ApprovalRequest.approve_writes`, checked against the gate's plans:
  - `unknown_write`, `write_not_optional` and `approve_writes_with_reject` as `422`
  - stored in `approvals.approved_writes` (the same migration)
  - `gate.approved` details add the ids
- [ ] The event sink sets `runs.run_record`'s outcome and writes the audit events `run_record.pushed`, `run_record.skipped` and `run_record.failed` (codes and paths only).
- [ ] `GET /runs` and `GET /runs/{id}` return `run_record`. Regenerate the OpenAPI and the web types.
- [ ] Tests run from `packages/api`: endpoint shapes, every `422`, the frozen value on rerun, and the audit rows.

## 5. Web

- [ ] Gate (dock, Inbox, review sheet): in "What approving does", the record item has a checkbox that starts unchecked. The preview is shown with the sanitised Markdown component, there is a public-repo warning when prompts are included, and Approve sends `approve_writes`. `run_record.gate` uses the plain Approve and Reject.
- [ ] Console: the record step's Output shows "Run record pushed" with a link to `summary.md` (`href` on GitHub) and the commit as an `IdChip`, or the skip or failure reason. A failed push shows a warning banner on a completed run.
- [ ] Settings › Integrations › GitHub: a "Run records" section with switches for "Write a run record to `agentic/runs/v1`" and "Include prompts", and loading, error and saved states.
- [ ] Builder panel: `run_record.enabled` and `include_prompts` as Workspace default, On or Off.
- [ ] Vitest for each of these. Playwright: a gate with the record item, approve without it, and the run shows "skipped". axe and layout at 375 and 1440 px, light and dark.

## 6. Specs, docs and a real run

- [ ] `specs/tech-stack.md`:
  - a "Run record (14.5, API contract)" section
  - the `push_record` write plan
  - the expiry exception in "Gate review"
  - audit rows
  - Settings and Run console lines
  - the redaction module fixed to `agentic_secrets.patterns`
  - decisions-log rows from requirements
- [ ] `docs/integrations/run-records.md` (layout, schema, `git show origin/agentic/runs/v1:runs/<id>/summary.md`, allowing `agentic/runs/*` in rulesets) and `docs/security/security-model.md`.
- [ ] Roadmap row 14.5 gets a plan link, and `CHANGELOG.md` an entry.
- [ ] A real Copilot run on a test repo, read step by step in the console, then the outsider check (see validation). Add a `lessons.md` entry if the run finds something the tests missed.

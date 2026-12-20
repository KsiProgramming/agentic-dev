# Run record in the repo

Roadmap phase: 14.5
Branch: plan/14.5-run-record-repo

## Context

14.5 is the last phase of Milestone 14 (Provenance and understanding). Today the story of a run (its workflow version, steps, cost, gates and pull request) lives only in our Postgres. A team that moves deployments, loses its database or stops using the platform loses it, and an auditor needs platform access to read it. 14.5 writes a short record of the run into the repo itself, on an orphan branch `agentic/runs/v1` that shares no history with the code. This serves principle 6 (Transparency), "Traceable delivery" and the self-hosted-first decision. The phase was promoted from the idea "Keep a run's record in the repo itself (opt-in)" (`ideas.md`), whose open questions this plan answers.

**What exists.**
- 14.1 puts `Agentic-Run`, `Agentic-Workflow` and `Agentic-Node` trailers on every platform commit, and a provenance section in the PR body (`agentic_sandbox.provenance`).
- 13.8 has each gate plan the outward writes after it (`planned_writes`, the hidden `<gate>.plan` step, `WritePlan`, `write_checked`). The engine checks each plan before writing and compares the result with it.
- 12.2 and 14.1 store each branch version with its `commit_log`. 14.3 stores `edit_counts` on approvals and runs. 13.3 stores the evidence pack.
- 14.4 redacts token-shaped strings (`agentic_secrets.patterns`). Note: tech-stack names this `agentic_runtime.redaction`. This PR fixes the spec to match the code.
- `push_bundle` (`agentic_github.push`) pushes from the worker, outside the sandbox, with the installation token.

**Depends on.** 14.1, 13.8, 12.2, 14.3 and 13.3, all done.

**Unblocks.** "Read Entire checkpoints when profiling a repo" (`ideas.md`) could later read our own records the same way. 20.4 (retention) has to say whether it reaches the repo's records. It does not: the repo belongs to the team.

## Scope

### In scope

**Opt-in.**
- A workspace setting `run_record: {enabled, include_prompts}`, both off by default. A workflow spec may override either field (`run_record` on the spec, set in the builder's panel). Each field is resolved as the workflow's value, else the workspace's.
- The resolved value is frozen on the run when it is created (`runs.run_record`), as `runs.policy` is. A rerun takes the value as it is at that time.
- The setting has its own endpoint (`GET`/`PUT /workspaces/{id}/run-record`), and a change writes the audit event `workspace.run_record_changed`.
- Only runs on a GitHub repo get a record.

**Where the record is written.**
- On the branch `agentic/runs/v1`. The first push creates it as an orphan commit with a `README.md` that explains the branch.
- Each run adds `runs/<run-id>/record.json` and `runs/<run-id>/summary.md` in one commit. The commit carries the 14.1 trailers (node `run_record`) and is authored by the agent identity.
- The `Agentic-Run` trailer is the pointer: the record's path follows from the run id. When a record is planned at the same gate, the PR body's provenance section names the path.
- Nothing is ever force-pushed. If another run pushed first, the push fetches again and retries. A step that runs again and finds its own record already there pushes nothing.

**What the record holds** (`schemas/run-record.v1.json`):
- **The run:** id, `recorded_at`, trigger, `rerun_of` / from step, the workflow ref (14.1), template or workflow name and version, the provider and models, the repo, base and base SHA.
- **Each top-level step:** status, active time and usage (tokens, `estimated_usd`, `cost_complete`). Run totals with active and waiting time kept apart (rule 4).
- **Each gate pass:** decision, time, actor (`workspace` until users exist), edited files and `edit_counts`, selection count, and evidence and review summaries (check statuses, finding counts).
- **The writes:** branches with their `commit_log`, the pull request (URL, number, head, base), and each write's `write_checked` outcome.
- **Counts:** protected-path attempts and breakers tripped.
- **Left out:** secrets, file contents and diffs, agent output, approvers' comments.
- **With `include_prompts` only:** each agent step's instructions and input, and approvers' comments, capped at 16 KB each.
- **Redaction:** the whole record passes the live-secret redaction and then the pattern redaction before it is planned and before it is pushed.
- **Size caps:** `record.json` at most 1 MB and `summary.md` at most 64 KB. Past a cap, steps are cut and the record says `truncated`.
- **`summary.md`:** readable on GitHub with no access to the platform. The platform writes all of its text. Agent-written strings (commit subjects) are escaped in code spans, never raw Markdown (rule 11).

**At a gate that has a PR.**
- The compiler adds a hidden `run_record` step at the end of the root sequence. The last gate that certainly runs before it plans it, like any 13.8 write. For "Build from a spec file", that is the PR's gate.
- The plan is its own item: a new `WritePlan` action `push_record` with `optional: true`. Approving the gate does **not** push the record. The approval must list it in `approve_writes: [write_id]`. In the UI this is a checkbox that starts unchecked.
- The plan shows the branch, the path, the `summary.md` preview and a warning when the repo is public and prompts are included. Its `pending` lists what is known only later: the PR URL, the final cost and the steps after the gate.
- The plan check compares only the branch and the path. The rest is shown, never a precondition (lessons rule 22).
- An approval that does not list the record skips it: event `run_record_skipped` (`reason: not_approved`), audit `run_record.skipped`.
- `422` errors: `unknown_write`, `write_not_optional`, `approve_writes_with_reject`.

**Report-only runs** (for example Audit, which has no gate today).
- When no gate plans the record, the compiler adds a `run_record.gate` before it, titled "Push the run record?". Approving it pushes the record. Here the record is not optional: it is the gate's only item.
- Rejecting the gate or letting it expire ends the run **`completed`**, with "run record not pushed" (`run_record_skipped`, reason `rejected` or `expired`). The work is done, so the run is never cancelled. This is an exception to 11.3 and is written in tech-stack.
- The time at this gate counts as waiting time, not active time.
- Autonomous mode (9.7) still stops at this gate, as at any write gate.

**Push failures are contained.**
- Branch protection, a ruleset or a network error ends the step with `run_record_failed` (a fixed code and a message) and audit `run_record.failed`.
- The run still ends `completed`, because the PR is already open, and the console shows a warning.
- A successful push writes `run_record_pushed` (`branch`, `path`, `commit`, `url`) and audit `run_record.pushed`.

**API and console.**
- `GET /runs/{id}` and `GET /runs` return `run_record: {enabled, status: pending|pushed|skipped|failed, reason, url, commit}`.
- The run console shows the record step. When pushed, its Output links to `summary.md` on GitHub. Otherwise it gives the reason.
- The gate (dock, Inbox, review) shows the record item with its checkbox and the preview, rendered as sanitised Markdown.
- Settings › Integrations, GitHub card: a "Run records" section with two switches and a line saying that prompts in a public repo can be read by anyone.
- The builder's workflow panel: "Run record" and "Include prompts", each set to Workspace default, On or Off.
- The new event types are added to `EVENT_TYPES` (lessons rule 21).

**Specs and docs.**
- tech-stack: a "Run record (14.5, API contract)" section, the write-plan action, the gate exception, audit rows, the redaction module name fixed, and decisions-log rows.
- `docs/security/security-model.md` (what is published and what is not).
- A new `docs/integrations/run-records.md`: the branch layout, the schema, and how to read a commit's record from its trailer.
- roadmap: a plan link on row 14.5.
- `CHANGELOG.md`.

### Out of scope

- A record per follow-up run (7.6) pushed onto an existing PR. A follow-up is a run with a PR gate, so it gets its own record. Rewriting the original run's record is out.
- Deleting or rewriting records (retention, 20.4). The branch belongs to the team.
- Signing the record commit.
- Agent output, diffs or file contents in the record, even with `include_prompts`.
- A trailer added after the fact. Commits are made before the record, so the path is derived from `Agentic-Run`.
- Names or emails. Approvals stay "workspace" until users and sign-in exist.
- Changing the roadmap's "Next up" line once Milestone 14 is done. That goes in its own PR, per the roadmap's rule.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Opt-in level | Workspace setting with a workflow override, frozen on the run | The roadmap row says "per workspace or workflow". Freezing it matches `runs.policy`, so a resumed run behaves the same. |
| Gate for the push | Its own optional item at the PR's gate, unchecked by default (interview) | The row says "never implied by approving the PR". It is a write, so it needs a gate (principle 3). |
| How it is built | A hidden `run_record` step at the end of the root sequence, calling `github.pushRunRecord` with `plan` mode, planned by 13.8 (interview) | Reuses `planned_writes`, the plan check and `write_checked`. The spec and the graph are unchanged, so AC-2 conformance and versions are not affected. |
| Report-only runs | A `run_record.gate` added when no gate plans the record. Reject or expiry ends the run `completed` (interview) | The work is done. Cancelling a finished audit only because nobody approved the record would lie about the outcome (principle 8, numbers are truthful). |
| When the record is built | In the record step, so after the PR is opened. The gate shows a preview, and the parts known only later are `pending`. | The record then holds the PR URL and the cost up to that point. The plan check stays honest (lessons 22). |
| Push mechanism | Worker-side git in a temp dir: fetch the branch tip, write the blobs, `commit-tree` with the tip as parent, push as a fast-forward, retry up to 3 times on a race | The sandbox never holds the token. A per-run folder means concurrent runs never conflict. Never force-pushed. |
| Pointer from the code | The path follows from `Agentic-Run`. The PR body names it when a record is planned. | Commits are made before the record exists. Adding a trailer later would change SHAs (14.1's rationale). |
| What is published | Metadata by default. Prompts and approvers' comments only with `include_prompts`. Never secrets, contents, diffs or agent output. Pattern redaction runs on everything. | Answers the idea's open question: a public repo must not leak repo content or prompts by default (principle 5). |
| A failed push | Contained: `run_record_failed`, and the run ends `completed` | The PR is already open. Failing the run would misreport what happened. |
| Branch name | `agentic/runs/v1` | The `v1` lets a later format change start a new branch. |

## Open questions

- **PR body wording.** When the record is planned but then skipped, the PR body names a path that does not exist. The plan words it as "pushed if approved at the gate". Is that enough, or should the line be dropped?
- **Rulesets.** Some organisations block new branch names with rulesets. The docs will say to allow `agentic/runs/*`. Should Settings check this ahead of time (read the repo's rulesets)? This plan only reports the failure when it happens.

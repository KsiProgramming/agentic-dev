# Run records

A run can write a short record of itself into the repo it worked on, so its story (workflow, steps, cost, gates, pull request) outlives the platform's database and can be read by someone with no access to the platform. It is opt-in and off by default.

## Turn it on

- **Workspace:** Settings › Integrations › GitHub › Run records, or `PUT /workspaces/{id}/run-record` with `{"enabled": true, "include_prompts": false}`.
- **One workflow:** in the builder's workflow panel, "Run record" and "Include prompts" can each be Workspace default, On or Off (`run_record` on the workflow spec).

The setting a run is created with is frozen on it. Only runs on a GitHub repo get a record.

Turning it on does not push anything by itself. At the gate that guards the pull request, the record is listed apart from the PR ("What approving does"), unticked, with a preview of `summary.md`. Approve with it ticked and the record is pushed after the PR is opened; approve without it and nothing is pushed. A run with no such gate (for example Audit) stops at its own gate, "Push the run record?": approving pushes, and rejecting or letting it expire ends the run as completed with nothing pushed.

## Layout

The records live on one orphan branch, `agentic/runs/v1`. It shares no history with your code and holds no code.

```
README.md                  what the branch is
runs/<run-id>/record.json  the record as data (schema below)
runs/<run-id>/summary.md   the same, readable on GitHub
```

The first push creates the branch with a root commit that has only `README.md`. Each run then adds one commit with its folder, authored by the agent identity, with the `Agentic-Run`, `Agentic-Workflow` and `Agentic-Node` (`run_record`) trailers. The branch is never force-pushed; if another run pushed first, the push fetches and retries (up to 3 times). A step that runs again and finds its record there pushes nothing.

## Schema

`record.json` follows [`schemas/run-record.v1.json`](../../schemas/run-record.v1.json) (`schema_version: 1`; the `v1` in the branch name is the format's version). Top-level fields:

| Field | Holds |
|---|---|
| `run` | `id`, `recorded_at`, `status`, `trigger`, `rerun_of`, `workflow_ref` (the `Agentic-Workflow` value), workflow name and version, template, provider, models, repo, base and `base_sha` |
| `totals` | `active_ms` and `waiting_ms` (time at gates, kept apart), `usage` (tokens, `estimated_usd` as a decimal string, `cost_complete`) |
| `steps` | each top-level step: status, `active_ms`, usage |
| `gates` | each gate pass: decision, time, `actor` (`workspace`), edited paths, `edit_counts`, evidence check counts, review finding counts |
| `writes` | `branches` with their `commit_log`, the `pull_request` (URL, number, head, base) and `checks` (each write compared with its plan) |
| `protected_path_attempts`, `breakers_tripped` | counts |
| `prompts` | only with `include_prompts` (see below) |
| `truncated` | `true` when the record was cut to fit 1 MB |

## Read a record from a commit

Every commit the platform makes carries an `Agentic-Run` trailer. That id is the record's folder name.

```bash
# the run behind a commit on your code
git log -1 --format='%(trailers:key=Agentic-Run,valueonly)' <commit>

git fetch origin agentic/runs/v1
git show origin/agentic/runs/v1:runs/<run-id>/summary.md
git show origin/agentic/runs/v1:runs/<run-id>/record.json | jq .

# one commit per run, with its trailers
git log --format='%h %s%n%(trailers)' origin/agentic/runs/v1

# the branch has no common history with your code
git merge-base origin/agentic/runs/v1 origin/main || echo "no shared history"
```

When the record was planned at the same gate as the pull request, the PR's provenance section also names its path. If the record was then not pushed, the path does not exist.

## Rulesets and branch protection

Some organisations block new branch names with rulesets. Allow pushes by the GitHub App to `agentic/runs/*` (the branch is created by the first push and then only fast-forwarded). Rulesets match a branch with GitHub's own globs: `*` never crosses a `/`, and a pattern ending in `/**` did not match `agentic/runs/v1` in our check (use `agentic/**/*`, or `agentic/runs/*` to name the branch's folder). Checked on a real repo on 2026-12-20: a ruleset with the `update` and `creation` rules on `agentic/**/*` refused the push. If the push is refused, the run still ends as completed: the console shows "Run record not pushed" with the code `push_refused`, and the audit log has `run_record.failed`.

## What is and is not published

- **Published:** run, workflow and repo identifiers; each step's status, active time and usage; each gate's decision, time, edited paths and line counts, check statuses and finding counts; commit subjects and SHAs; the pull request's URL; counts.
- **Never published:** secrets and tokens, file contents, diffs, agent output, names and emails.
- **Only with `include_prompts`:** each agent step's instructions and input, and approvers' comments, at most 16 KB each. In a public repo anyone can read them: the gate warns you.
- **Redaction:** live secrets and token-shaped strings become `[REDACTED:<kind>]` in every string before the record is previewed or pushed. Commit subjects and prompts are written by agents and people, so a secret that matches no pattern is not caught.
- **Rendering:** `summary.md` is written by the platform and puts every agent- or repo-written string in a code span, so it never renders as a link, image or HTML.
- **Retention:** the platform never rewrites or deletes a record, and its own retention does not reach your repo. Remove records with your own git tools.

See the [security model](../security/security-model.md#what-a-run-record-publishes-145) and `specs/tech-stack.md` → "Run record (14.5, API contract)".

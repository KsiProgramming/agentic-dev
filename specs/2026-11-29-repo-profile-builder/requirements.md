# RepoProfile builder

Roadmap phase: 9.1
Branch: plan/9.1-repo-profile-builder

## Context

Milestone 9 (Flow Architect) is next up. The Architect turns "a goal and repo context" into graph operations (mission, "Flow Architect"), and its first draft must come within 60 s "for a profiled repo" (mission, success measures). 9.2's `get_repo_profile` and every later Architect phase read the profile built here, and so will the template ideas marked "profile → agent" in `ideas.md`.

Today each agent learns the repo again in each run: `repo.list_modules`, then a series of `list_files` and `read_file` calls, paid for in tokens every time. The facts are already worked out in three places that agree by design: modules (`agentic_tools.repo.stack`), languages and linters (`agentic_tools.scan.stack`), and package managers and lockfiles (`agentic_tools.build`). Since 12.2, a run records the commit it started from (`runs.base_sha`), so "the repo at this SHA" is a stable key.

This phase builds the profile once per commit, caches it, and gives it to agents and people:

- **Facts:** deterministic and free (no model call).
- **Summary:** a short one, from one cheap model call.
- **Where it's shown:** a `repo.profile` read tool, an API and a console view.

It changes what agents receive, so the "Done when" check needs a real run (lessons rule 1). The user chose **GitHub Copilot** as the provider for that run.

Principles that drive it:

- **5:** repo content and the model's summary of it are data, never instructions.
- **6:** the profile pass is visible in the event log and costed.
- **7:** a thin slice; the Architect's tools are 9.2.

## Scope

### In scope

- **The `RepoProfile` model** (Pydantic, exported JSON Schema `schemas/repo-profile.v1.json`, with a `profiler_version`), holding:
  - the commit SHA;
  - modules (path and kind, as `repo.list_modules` reports them), each with:
    - its languages and their file counts;
    - its package manager and lockfile (from the `build` detection);
    - its test runner and frameworks (from manifest dependencies);
    - the checks the platform can run on it (the lint engine `plan_lint` picks, build and test support, coverage support from 13.4 and 13.11);
  - for the repo as a whole:
    - languages, with file counts and total size;
    - CI files (`.github/workflows/*`, `azure-pipelines.yml`, `.gitlab-ci.yml`, `Jenkinsfile`);
    - which agent rule files exist (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`): their paths only, because their content is 15.1's;
    - the README's path and its first 4,000 characters;
    - the top-level folder list;
    - a `truncated` flag on every capped list.
- **The profiler script:** one script run in the sandbox with no user argument, which reuses the existing `MODULES_SCRIPT` and scan probe. The facts come from code shared with the scanners and the build tools, so the profile never disagrees with them.
- **A small-model summary:** one call with no tools on the run's default provider:
  - Claude runs use the cheapest Claude model in the price table.
  - Copilot runs use the workspace's `copilot_model`, else `COPILOT_MODEL`.
  - The model gets the facts, the README excerpt and the top-level list, between `<repo-profile>` tags as data, plus `NO_TOOLS_INSTRUCTION`.
  - It returns plain text of at most 1,200 characters, cut when longer.
  - Its usage is a run-level `usage` event, so the run's cost and budget include it.
- **The cache:** a `repo_profiles` table keyed by `(workspace_id, repo, sha, profiler_version)`, with the facts, the summary, who made the summary (`summary_provider`, `summary_model`), `built_by_run_id` and the build time.
- **The worker builds or reuses it** on a run's first attempt, after the clone and `record_base_sha`, before the first step:
  - **Cache hit:** reuse the profile and make no model call.
  - **Cache miss:** build the facts, store them, then add the summary.
  - **Facts present but no summary:** add the summary only.
  - **Resumes and reruns from a step:** these start at the same `base_sha`, so they hit the cache.
  - Each run writes one `repo_profile` event: `status` (built, reused or failed), `sha`, `profiler_version`, `built_by_run_id`, `summary` (ok, failed or skipped) and `ms`.
- **The `repo.profile` tool:** a read tool on the `repo` server that returns the profile of the run's base commit, facts and summary, as structured data. Its description says it describes the repo as the run found it, not a writer's branch. Its 13.9 manifest marks it `reads_private` and `reads_untrusted`. It is granted wherever a built-in template grants `repo.list_modules`.
- **The API:** `GET /workspaces/{workspace_id}/repo-profiles?repo=<owner/name>&sha=<sha>` returns the profile, its `built_by_run_id` and the build time. Without `sha` it returns the newest. It answers `404 profile_not_found`.
- **The console view:** the run console shows the run's profile in a sheet opened from the repo in its header:
  - the SHA as an `IdChip`;
  - "Built by this run", or "Reused from run …", as an `IdChip` link;
  - a stat strip with module, language, file and CI counts;
  - the modules table from `md` up, cards below;
  - the summary as plain text, labelled with the model that wrote it;
  - loading, empty ("No profile for this run") and error states.

### Out of scope

- The Architect's tools (`get_repo_profile`, `list_primitives`, …): 9.2. It reads the store this phase builds.
- Reading the content of rule files and following them: 15.1.
- Git history, Entire checkpoints and `repo.history_context`: clones are shallow (depth 1), and the idea stays in `ideas.md`.
- Per-module summaries, or putting the profile into every agent's "# The run" context: later, once 9.x shows what the Architect needs.
- A profile of a writer's branch or of the integration branch: the profile describes the base.
- Sharing profiles across workspaces: a private repo's profile never leaves its workspace.
- Retention and removal of old profiles: 20.4.
- A repo page outside the run console.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| What is deterministic | Every fact; only the summary is a model call | Free, repeatable and testable on fixtures. The facts reuse the scanners' and build tools' detection, so the platform has one answer about a repo's stack. |
| Cache key | `(workspace_id, repo, sha, profiler_version)` | The "Done when" asks for reuse at the same SHA. Keying by workspace keeps a private repo's profile inside the workspace that can read it. A new `profiler_version` (new facts, changed detection) rebuilds the profile instead of serving a stale shape. |
| When it is built | By the worker, on a run's first attempt, before the first step | The run's sandbox is already cloned at `base_sha`. Every run, every agent and 9.2 find it ready. Resumes and reruns hit the cache because their SHA is the same (12.2). |
| Which provider writes the summary | The run's default provider and its cheap model; the summary records which | A Copilot-only workspace still gets a summary (lessons rule 11: the provider a run uses decides what it needs). Triggered runs are on Claude anyway (8.3). |
| A failed profile | Never fails the run: a `repo_profile` event with `status: failed` and a fixed reason, and the tool answers with a fixed "no profile" text | The profile helps; it is not required. A run that worked before 9.1 must still work. |
| A failed summary | The facts are stored without a summary; the next run at the same SHA tries the summary again | The facts are the expensive part to get wrong and the free part to keep. |
| Two runs racing on one key | The facts row is inserted with `on conflict do nothing`; the run that loses reads the winner's row and reports `reused`; a duplicate summary call is possible and accepted | Rare, cheap, and simpler than a lock across a model call. |
| How agents get it | A tool (`repo.profile`), not the system prompt | It costs nothing for agents that never ask. 9.2's Architect tool wraps the same read. Putting it into every agent's context is left until a real run shows that it helps. |
| Trust | The README excerpt and the summary are data: between tags for the summarising model, plain text in the console (CLAUDE.md rule 11), and the tool's manifest is `reads_untrusted` | Principle 5; 13.9's trifecta check sees the leg. |

## Open questions

- How the console groups and shows a run-level `usage` event (`node_id: null`) in the cost per step: settled in task group 3 against the run summaries code, and recorded in tech-stack.

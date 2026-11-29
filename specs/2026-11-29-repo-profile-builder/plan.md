# Plan: RepoProfile builder

Work is contract first: the model, then the cache, then the worker, then the readers (tool, API, console). Each group leaves `main` working. Read `specs/lessons.md` before groups 3 and 4 (they change what agents receive).

## 1. The profile model and the profiler (facts only)

- [x] `agentic_tools/repo/profile.py`:
  - `RepoProfile`, `ModuleProfile`, `LanguageCount`, `ModuleChecks` (Pydantic, `extra="forbid"`);
  - `PROFILER_VERSION = 1`;
  - `PROFILE_SCRIPT`: no user argument. It reuses `MODULES_SCRIPT` and the scan probe, and lists CI files, rule files, the README, top-level folders and file counts by extension, with every list capped;
  - `read_profile(stdout, sha) -> RepoProfile`.
- [x] Get the checks per module from the existing code, not a copy of it: `plan_lint` (lint engine or skip reason), the `build` detection (manager, lockfile), and the 13.4 and 13.11 runners (test runner, coverage support).
- [x] Get frameworks and the test runner from the manifests already read (`pyproject.toml` dependencies, `package.json` dependencies, `*.csproj` package references), using a small fixed table. An unknown framework is not listed.
- [x] Export `schemas/repo-profile.v1.json` the way the other schemas are exported, and add it to the schema export check.
- [x] Fixture repos under `packages/tools/tests/fixtures/profile/`: Python with uv and pytest, Node with pnpm and Vitest, .NET with xUnit, a monorepo (Python, Node and a `.github/workflows`), an empty repo, and a repo with an `AGENTS.md` and a large README. (Built in the test file as file maps, not as directories, as `test_list_modules.py` does: no CRLF to normalise.)
- [x] `test_repo_profile.py`: one test per fixture on the script's output read back (through the scripted sandbox, as the scan tests do), plus the caps and `truncated`. Normalise CRLF in fixtures (memory: Windows `write_text`).
- [x] Check that git sees the new files: `git status --short` and `git check-ignore -v` (lessons rule 12).

## 2. The cache

- [x] `agentic_store/models.py`: a `RepoProfileRow` with these columns:
  - `workspace_id`, `repo`, `sha` (40), `profiler_version`;
  - `facts` (JSONB) and `summary` (text, null);
  - `summary_provider`, `summary_model`, `summary_error` (fixed code, null);
  - `built_by_run_id` and `created_at`;
  - a unique key on `(workspace_id, repo, sha, profiler_version)`.
- [x] Alembic `0047_repo_profiles`.
- [x] `agentic_store/repo_profiles.py`:
  - `get_profile(key)`;
  - `insert_facts(key, facts, run_id)`: `on conflict do nothing`, and returns the stored row and whether this call wrote it;
  - `set_summary(key, summary, provider, model)`;
  - `set_summary_error(key, code)`;
  - `latest_profile(workspace_id, repo)`.
- [x] Store tests (Testcontainers Postgres): a miss, then a hit; another SHA misses; a version bump misses; another workspace misses; two concurrent `insert_facts` leave one row, and one of them reports that it lost; `set_summary` on a row with none.

## 3. The worker builds or reuses it

- [x] `agentic_worker/repo_profile.py`: `ensure_profile(run, sandbox, sessions, runtime_router, sink)`, called once on the first attempt, after `record_base_sha` and before the first step. It is skipped when the run has no sandbox or no `base_sha`.
  - Read the cache. On a hit with a summary, emit `repo_profile` `reused` and stop.
  - On a miss, run `PROFILE_SCRIPT` with a 30 s timeout, `read_profile` the output, then `insert_facts`.
  - When there is no summary yet, make one summary call through the `ProviderRouter` on the run's default provider:
    - model: the cheapest Claude model in the price table, or Copilot's default model;
    - no tools, `NO_TOOLS_INSTRUCTION`, and the facts as data between `<repo-profile>` tags;
    - its `usage` is emitted with `node_id: null`;
    - the text is cut at 1,200 characters, then `set_summary` is called, or `set_summary_error` with a fixed code when the call fails.
  - Emit one `repo_profile` event: `status`, `sha`, `profiler_version`, `built_by_run_id`, `summary` and `ms`.
  - Any profiler failure gives `status: failed` with a fixed reason, and the run goes on.
- [x] The summarising agent's instructions go in a constant, with a test that asserts what it **receives**: system prompt, input tags, no tools, and the model on each provider (lessons rule 1).
- [x] Budget and cost:
  - check that the budget meter counts a run-level usage event (3.3);
  - check what `GET /runs/{id}` and the console's cost per step do with `node_id: null`;
  - decide where it is shown (a "Repo profile" line in Usage) and record that in tech-stack (the open question).
- [x] Worker tests (fake runtime and the `FakeCopilotConnector`):
  - the first run at a SHA builds and summarises;
  - a second run at the same SHA reuses the profile and makes no model call;
  - a run at a new SHA builds again;
  - a resumed attempt does not rebuild;
  - a profiler failure leaves the run going;
  - a failed summary is filled in by the next run;
  - a Copilot run's summary goes to Copilot.

## 4. The `repo.profile` tool

- [x] `repo/server.py`:
  - a `profile` read tool (add it to `READ_TOOLS`) that returns the run's profile from the store through a reader the worker passes in, as `ReadableWriters` is passed;
  - with no profile, it returns the fixed text "No profile was built for this run.";
  - its strict schema takes no arguments except the tool-intent `description`.
- [x] Add a `tool_manifests.TOOL_MANIFESTS` entry: `reads_private` and `reads_untrusted`. Update the node manifests and palette, which are generated.
- [x] Grants: add `repo.profile` wherever a built-in template grants `repo.list_modules` (Generate docs, Audit, SDD spec writer, Plan build and review lead), and check each agent's instructions still say what its tools read (lessons, "Rules for writing workflows").
- [x] Tests:
  - the tool returns the stored profile;
  - it returns the fixed text when there is none;
  - the trifecta manifest test passes;
  - an engine test shows a granted agent's request lists `repo.profile`.

## 5. API and console

- [x] `agentic_api`: `GET /workspaces/{workspace_id}/repo-profiles?repo=&sha=` (`getRepoProfile`), answering `404` for an unknown workspace and `404 profile_not_found`. Regenerate the OpenAPI client.
- [x] Read `specs/tech-stack.md` → "UI design system", `specs/design-language.md` and `web/AGENTS.md` first.
- [x] `web/src/runs/repo-profile-sheet.tsx`, opened from the repo label in the console header. It uses:
  - `PageHeader`-less sheet content;
  - `IdChip` for the SHA and for the run that built it;
  - one `StatStrip` (modules, languages, files, CI);
  - a modules table from `md` up and cards below;
  - the summary as plain text with its model;
  - `LoadingState`, `EmptyState` and `ErrorState`.

  Use tokens only, with `focusable={false}` in rows.
- [x] Component tests (Vitest): built vs reused, no profile, error, a summary that holds HTML or Markdown (shown as text).
- [ ] e2e (written in `a11y.spec.ts` and `layout.spec.ts`, **not run**: they need the compose stack): open the sheet from a finished run in the e2e stack; add the sheet to `a11y.spec.ts` and `layout.spec.ts` (375, 768, 1440; light and dark).

## 6. Specs, docs and the real runs

- [x] `specs/tech-stack.md`:
  - a "Repo profile (API contract)" section: the model, the cache key, when it is built, the summary, the event, the tool and the endpoint;
  - a line under Tool layer for `repo.profile`;
  - a console line under UI design system;
  - decisions-log rows (cache key per workspace, summary on the run's provider, failure is not fatal, tool rather than context).
- [x] `specs/roadmap.md`: add the 9.1 plan link to its row. CI marks the phase done.
- [x] `CHANGELOG.md`: an entry under `## [Unreleased]`.
- [x] `docs/`: a short paragraph in the architecture doc on where the profile comes from.
- [ ] Run for real **on GitHub Copilot** (a personal connection) against a real repo, twice at the same SHA, and read both in the console's Activity tab step by step (see validation.md). Add an entry to `specs/lessons.md` if the real run shows something the tests did not.

## Differences from the plan, found while building

- **No total size** in the profile: the sandbox image is Alpine and its `find` has no `-printf`; file counts only.
- **`repo` in the event**: the `repo_profile` event carries the cache's `repo` as well as the `sha`, so the console can ask for the profile without guessing how the repo was keyed.
- **Events are written last**, together, right before the graph starts, and `run_workflow` takes `next_seq`: a worker killed while it profiles leaves no event, so the next attempt still starts the run (the first test run showed duplicate event seqs without it).
- **The summary's cost belongs to no step.** The timeline drops events with no node; the run's totals and budget include it (`Ensured.spent`). Recorded in tech-stack, Repo profile (API contract).
- **Grants:** the hub of an orchestrator and review lenses may take `repo.profile` (`READ_TOOLS` in the spec), and Generate docs, Audit, the SDD lead and Plan, build and review's lead are granted it.
- **Known red tests on main** that stay red: `test_build_runtime::test_the_fake_runtime_is_the_default`, `test_copilot_setup::test_on_the_fake_stack_…` and four SDD/spec-file tests in `test_worker.py` (they fail identically with this change stashed).

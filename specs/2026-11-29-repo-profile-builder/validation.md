# Validation: RepoProfile builder

## Done when (from roadmap)

> Profile reused across runs at the same SHA

Made checkable:

- A second run on the same repo at the same commit shows `repo_profile` `reused`, with the first run as `built_by_run_id` and no summary call or cost of its own.
- A run at a new commit builds again.
- An agent that calls `repo.profile` gets the facts and the summary.

## Automated checks

- [ ] **Profiler** (`packages/tools/tests/test_repo_profile.py`): each fixture repo gives the expected profile:
  - Python with uv and pytest;
  - Node with pnpm and Vitest;
  - .NET with xUnit;
  - a monorepo with CI;
  - an empty repo;
  - a repo with `AGENTS.md` and a large README.

  It also covers the caps and `truncated`, and checks that the modules and checks match `repo.list_modules`, `plan_lint` and the `build` detection for the same fixture.
- [ ] **Schema:** `schemas/repo-profile.v1.json` is exported and the schema export check passes.
- [ ] **Store** (Testcontainers Postgres):
  - a miss, then a hit;
  - another SHA, a version bump or another workspace each miss;
  - concurrent inserts leave one row;
  - a summary is added to a row that had none.
- [ ] **Worker** (fake runtime and `FakeCopilotConnector`):
  - the first run builds;
  - a second run at the same SHA reuses the profile with no model call;
  - a new SHA builds again;
  - a resume does not rebuild;
  - a profiler failure leaves the run running, with `status: failed`;
  - a failed summary is filled in by the next run;
  - the summary call goes to the run's provider (Copilot for a Copilot run).
- [ ] **What the summariser receives:** system prompt, `<repo-profile>` data tags, no tools with `NO_TOOLS_INSTRUCTION`, and the model per provider (lessons rule 1).
- [ ] **Tool:**
  - `repo.profile` returns the stored profile, or the fixed "no profile" text;
  - the trifecta manifest test (13.9) passes;
  - a granted agent's request lists the tool.
- [ ] **Cost:** a run-level summary usage is counted in the run's cost and by the budget meter.
- [ ] **API:** `getRepoProfile` answers 200, `404 profile_not_found` and `404` for an unknown workspace.
- [ ] **Web:**
  - `pnpm lint && pnpm typecheck && pnpm test`: sheet states, built vs reused, a summary with HTML shown as text;
  - `pnpm test:e2e`: the sheet opens from a finished run; `a11y.spec.ts` and `layout.spec.ts` cover it.
- [ ] **Backend:** ruff, pyright strict and the package tests (API tests from `packages/api`, per memory). Never run `packages/sandbox/tests` whole.
- [ ] **CI:** all checks green, including "Roadmap phase marked done".

## Manual / demo checks

- [ ] **Real run 1, GitHub Copilot:**
  - With a personal GitHub connection, start "Generate docs" (or "Audit codebase") on a real repo with provider Copilot.
  - In the console:
    - the `repo_profile` event says `built`, with the SHA, and a Copilot usage for the summary;
    - the repo sheet shows the stat strip, the modules and the summary ("by <Copilot model>");
    - in the Activity tab, an agent calls `repo.profile` and its next calls build on the answer, with no blind re-listing of the repo.
  - Read every step.
- [ ] **Real run 2, GitHub Copilot, same repo, same commit:**
  - the `repo_profile` event says `reused`;
  - `built_by_run_id` is run 1, linked from the sheet ("Reused from run …");
  - there is no summary usage on this run;
  - its agents get the same profile.
- [ ] **New commit:** a commit pushed to the repo makes the next run's event say `built` with the new SHA.
- [ ] Look at the sheet at 375 and 1440 px, in light and dark.
- [ ] Note anything the real runs show that tests did not in `specs/lessons.md`.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] The two real Copilot runs have been read step by step, and their run ids are in the PR description.
- [ ] `specs/tech-stack.md` (Repo profile API contract, tool layer, UI, decisions log), `specs/roadmap.md` (the plan link) and `CHANGELOG.md` are updated in the same PR.
- [ ] No token, secret or host path appears in a `repo_profile` event, the stored facts or the summary. The README excerpt is repo content and is shown as text only.
- [ ] A fresh clone of the branch has every new file (lessons rule 12).

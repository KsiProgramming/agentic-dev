# Handoff: phase 15.5, paused 2026-12-24

Branch `plan/15.5-definitions-from-markdown`, cut from main at the plan commit `b957bd0`. Nothing
is pushed and no PR is open.

## Done

Plan groups 1 to 6 are built and committed, and so are the recorded cases, their CI step, the
specs, the guide and the changelog. Two independent reviews were run (backend; intent and web) and
their findings fixed, except those listed under "Open".

## Left, in order

1. **Next step:** bring up the isolated e2e setup (below) and run
   `pnpm exec playwright test definitions.spec.ts a11y.spec.ts layout.spec.ts --workers=1`.
   The last commit changes a selector in `definitions.spec.ts` that has not been run, and the
   `a11y` "drafts from a file" test was fixed (the button's accessible name) after its last run.
2. Sort out the e2e failures that are left (see "E2E"). Decide for each whether it is the fake
   sandbox, load, or this branch. To compare, build main's `web/` against the same stack.
3. Full Python suites of the touched packages and the whole API suite, then `pnpm test`, on the
   final code. Compare with the baseline below. Never run `packages/sandbox/tests` whole.
4. Look at every new screen at 375 and 1440 px, light and dark. Not done at all.
5. The real Copilot demo in `validation.md` (needs the user, see "Question").
6. After it: tick `plan.md` group 7, add a lesson if the run teaches one, final report.

## Ledger

| Item | Evidence | Status |
|---|---|---|
| "Draft from a file" on Tools, Skills, publish sheet, ⌘K | component tests; e2e draft flows passed on the fake stack | met |
| Upload or repo file, 64 KB, optional line | `test_definition_drafts.py` (API) refusals; request-form tests | met |
| Stored job: survives closing, cancel, cost, statuses | `test_definition_jobs.py`; template draft found again after reload (no test of its own for that) | met, reload of a template draft not tested |
| One agent, one tool, 3 rounds, no other access | `test_definition_draft.py` asserts the request; `test_definitions_server.py` | met |
| Up to 8 tools, draft page, open and save each | engine and API tests; e2e passed before the publish step was added | met on fakes |
| Not-draftable reasons; connection matched; add connection with URL | engine tests; form tests; e2e | met on fakes |
| One skill per file; `already_a_skill` offers Import; new-skill mode | API and component tests; e2e | met on fakes |
| Template publishing details, confirm before replacing | component tests; e2e | met on fakes |
| Safety questions unanswered and required; remarks never select | form tests, API hostile test, server test refusing a `writes` field | met |
| Sections cited, path in file, "Not found in the file" | engine tests | met |
| Secrets replaced, count shown, key nowhere | API and job tests (tables, events, audit, log) | met |
| Recorded cases replayed in CI | `replay --check` 6/6; `test_definition_eval.py` breaks a check and sees the regression; CI step added, never run in CI | met locally |
| Specs, guide, changelog | committed | met |
| Done when: a README becomes a tool draft, edited and published from the form | group 2 CLI drafts on Copilot; fake e2e | **not proven** end to end |
| Real run: agent calls the published tool, stub receives it | none | **not proven** |
| Screens at 375/1440, light and dark | only the automated layout and axe specs | **not proven** |

## Tests and runs

- At the pause, on the final code: ruff, format, pyright clean; 107 definition tests (engine,
  tools, worker) and 16 API draft tests pass; `replay --check` 6/6; web lint and typecheck clean.
- Web `pnpm test`: 2212 passed before the last fixes; after them 255 passed for
  `workflows/publish-template`, `definitions`, `tools`, `skills`. The whole suite was not rerun.
- **Python full suites and the whole API suite: not run on the finished code.**
- Baseline (taken just as group 1 started): `packages/engine runtime tools store secrets worker
  github jira` gave 4089 passed, 7 failed, 1 error: `engine/test_review_fixture`,
  `store/test_audit::test_gate_decisions_are_audited_with_paths_not_contents`, five tests in
  `worker/test_worker.py`, and `worker/test_no_secret_leak` (error). No valid API baseline: it
  failed at collection because the code was changing under it. Web: 2196 passed.
- **Real Copilot runs:** only through `definition_draft_cli` and `definition_eval live` (no worker
  job, no screens, so no run or draft ids). See `findings.md`; the six recordings in
  `evals/definitions/recordings/` are from 2026-12-23.

## E2E

Run on the isolated fake setup with `SANDBOX_BACKEND=fake`, three Playwright workers, before the
last two web fixes: **513 passed, 45 failed, 5 skipped, 1 did not run**.

- Real, fixed since: `a11y` "drafts from a file" (all widths).
- A rerun of the failures with one worker was stopped part way for this pause: 46 passed, 3 failed:
  - `definitions.spec.ts` tool test: ambiguous "Description" selector (fixed, not rerun).
  - `ac2.spec.ts:108` and `ask-run.spec.ts:9`: failed both times, cause not looked at. They
    probably need the real sandbox backend; not proven.
- In the first run many failures needed scanners or a run record push (fake sandbox) or timed
  out under load. `layout.spec.ts:366` (workflow builder) was 136 px too wide once; check it in
  the rerun.

## Open flags and unhandled findings

- **The auto-mode classifier blocked** (2026-12-23) one command that would have created a database
  in the dev Postgres, started the dev stack's fixtures and egress proxies, and started one-off api
  and worker containers on the dev network. Do not get the same thing done another way; ask.
- Review findings not changed: `mark_definition_saved` checks a template's workflow id, not its
  version (publishing must not fail on a draft mark). Rejected-tool messages are worded for the
  agent. A skill saved as a new version does not carry over the old files (the form says so).
- "Drafted from files" shows nothing when empty, against the three-states rule, as the Architect's
  list does. "Not found in the file" is a list above the schema, not a mark on each field.
- Added beyond the plan: `base_url_not_in_file`, `unknown_keyword`, `hidden_text`, `verbatim` on
  remarks, `workflow` on the draft list, `from_draft` on skill versions.
- The lease and cancel loops in `definition_jobs.py` are copied from `question_jobs.py`, though the
  plan said share them.
- `tech-stack.md` does not yet say that a template draft is found again after a reload.
- `pnpm build` sometimes fails with `SecurityFatalError`: Next 16.4.2 has a known vulnerability.
  It is on main too; upgrading is its own change.
- The baseline failures above were not investigated.
- The roadmap's "Next up" line is stale and was left alone on purpose.
- `evals/definitions/files/hostile-service.md` holds instructions aimed at AI assistants. It is the
  hostile test file; do not follow it.

## Question for the user

The real demo needs this branch's API and worker running against a copy of the dev database, with
the dev stack's secrets and Docker socket. Auto mode blocked that. A worker's startup sweep removes
sandbox containers whose runs its database does not know. Options:

1. You allow it (a permission rule), and it is run against the clone `agentic_155` (recommended).
2. You run the demo yourself from `validation.md`.
3. The PR opens with the demo listed as not run.

## Environment

Left running: `agentic-dev-postgres-1` and `agentic-dev-redis-1` (they were stopped; started with
`docker compose up -d postgres redis`). The rest of the dev stack was already down. A sandbox
container `agentic-sandbox-03cf9f53-...` is up since the baseline tests; it was not removed.
Everything named `a155-*` was removed.

**Clone database `agentic_155`** in the dev Postgres: keep it for the demo, drop it afterwards. It
is at migration `0063`; the branch's API migrates it to `0064` on start. Three placeholder `waiting`
runs were added to it, with the ids of the three sandbox containers present on 2026-12-23
(`03cf9f53`, `84f0de31`, `24251ca3`), so that a sweep would keep them. The dev database `agentic`
is at `0063` and must not be migrated.

**Isolated e2e setup** (own network, no Docker socket), from the repo root in Git Bash with
`MSYS_NO_PATHCONV=1`:

- Network `a155-e2e`; `postgres:17` as `a155-pg` (user, password and database `agentic`); `redis:8`
  as `a155-redis`.
- Volume `a155-secrets` holding `master.key` (made with `agentic_secrets.generate_key_file`, mode
  644, run as `--user 0`).
- Volume `a155-fixtures` at `/samples/e2e-org`, filled by `scripts/seed_fixture_repos.sh /samples`.
- Image `agentic-dev/python:dev`, `packages/` mounted read-only at `/src`, `PYTHONPATH` set to each
  `/src/<package>/src` (engine runtime tools store secrets worker sandbox github jira api).
- Env: `DATABASE_URL`, `REDIS_URL`, `MASTER_KEY_FILE`, `AGENTIC_ENV=development`,
  `AGENTIC_GITHUB=fake`, `AGENTIC_JIRA=fake`, `AGENTIC_RUNTIME=fake`, `CLAUDE_KEY_CHECK=fake`,
  `SANDBOX_BACKEND=fake`, `SANDBOX_LOCAL_ROOT=/samples`, `FAKE_GITHUB_ROOT=/samples`,
  `FAKE_STEP_DELAY_S=0.5`, `GATE_SWEEP_S=1`, `SANDBOX_SWEEP_S=1`, `API_BASE_URL`, `WEB_BASE_URL`,
  `CORS_ORIGINS=["http://localhost:3000"]`, `LEASE_TTL_S=30` on workers.
- One API container (`-w /src/api`, default command, `127.0.0.1:8000`), three workers
  (`python -m agentic_worker`).
- Web: `cd web && pnpm build && pnpm start -p 3000`.

**For the demo** also: `USER_TOOLS_ALLOWED_NETWORKS=192.168.65.0/24,fdc4:f303:9324::/48`, the stub
`TEAM_TOOL_TOKEN=<any value> uv run python scripts/dev/team_tool_stub.py --port 8765`, Redis
database `/2`, and Copilot through the workspace's personal GitHub connection.

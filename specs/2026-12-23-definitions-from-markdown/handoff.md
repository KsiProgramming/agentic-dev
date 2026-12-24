# Handoff: phase 15.5, built and demonstrated 2026-12-24

Branch `plan/15.5-definitions-from-markdown`, cut from main at the plan commit `b957bd0`. Nothing
is pushed and no PR is open.

## Done

Plan groups 1 to 7 are built and committed, with the recorded cases, their CI step, the specs, the
guide and the changelog. Two independent reviews were run (backend; intent and web) and their
findings fixed, except those listed under "Open". The real run in `validation.md` passed on
GitHub Copilot, through the screens (`findings.md` has the draft and run ids).

## Left

1. Open the PR (`open-pr`). Its CI runs what was not run here (below), on the real sandbox.
2. The PR names every test not run (lesson 28).

## Not run or unproven

- The Playwright suite as a whole on the final code, and `tools.spec.ts`, `skills.spec.ts`,
  `published-templates.spec.ts` on it. The browser specs were stopped on the user's instruction, to
  do the real run.
- `packages/sandbox/tests` (never whole on a dev stack), and the Docker tests of `tools`
  (`*docker*` files and `[docker]` variants) and `worker` (`test_worker.py`,
  `test_rerun_from_step.py`, `test_audit_docker.py`): not run on the final code, to keep them
  away from the running stack.
- `github` and `jira` package suites: not touched by this branch.
- The recorded cases have never run in CI (`replay --check` passes locally, and
  `test_definition_eval.py` breaks a check and sees the regression).
- The new screens at 768 px on the real stack (the layout and axe specs cover that width on fakes).

## Suites on the final code (2026-12-24)

| Suite | Result |
|---|---|
| engine, runtime, secrets | 2077, 230 and 38 passed |
| store | 353 passed, 2 skipped, 1 failed (`test_audit`, red on main) |
| tools, without Docker tests | 727 passed, 8 skipped, 195 deselected |
| worker, without the three Docker files | 262 passed, 3 failed, all fixed; the three files then passed 35 of 35, three times |
| api | 662 passed, 2 failed: `test_stream_delivers_a_live_run_in_order` (red on main) and `test_a_run_calls_a_stored_workflow_at_the_version_it_names`; `test_runs.py` alone then passed 80 of 80 |
| web `pnpm test`, lint, typecheck | 2212 passed, clean |

The three worker failures were this branch's: two tests still expected the Architect fake to be the
outermost fake runtime, and a worker stopped right after claiming a draft did not release it
(fixed, with `test_a_worker_stopped_right_after_its_claim_releases_the_draft`). The run questions'
job (`question_jobs.py`, on main) has the same window. The worker container was rebuilt and
restarted with this fix after the demo.

## E2E so far

- `definitions.spec.ts`, `a11y.spec.ts`, `layout.spec.ts`, one worker, isolated fake stack:
  **456 passed, 24 failed, 3 skipped**. Every `definitions` test and every "drafts from a file"
  a11y and layout test passed. The failures are in "a scan step's findings", record push, and four
  tablet-768 layouts (published templates, workflow builder, builder with Architect chat, console
  with Edited tile). All six tablet ones also fail with main's `web/` on the same stack; the rest
  need scanners or a push that the fake sandbox does not have, and appear in main's CI list.
- The `web/` edit made after that run (ask for template drafts only while the publish sheet is
  open) is covered by vitest and by the real run, not by a browser spec.

## Already failing on main (do not look into these again)

Main's CI run `51184453713` (2026-12-22, the commit of #306):

- **E2E:** 19 failed, 1 flaky, 525 passed; among them `ac2.spec.ts:108`, `ask-run.spec.ts:9`,
  `graph.spec.ts:23`, `run-record.spec.ts:40`, `:63` and `:73`, record push, and the tablet
  layouts above.
- **Python:** 4 failed, 4994 passed:
  `api/test_explorer::test_a_session_ends_on_delete_idle_lifetime_and_a_new_secret`,
  `api/test_runs::test_stream_delivers_a_live_run_in_order`,
  `store/test_audit::test_gate_decisions_are_audited_with_paths_not_contents`,
  `worker/test_worker::test_an_approval_s_edits_are_committed_on_the_writer_s_branch`.

Also on main, seen on the running stack: once a secret is live, `RedactingFilter`
(`agentic_secrets/redact.py`) clears a record's `args`, and uvicorn's access formatter then prints
"--- Logging error ---" with a traceback for every request. The access lines are lost.

`.claude/skills/complete-phase/SKILL.md` has front matter that is not valid YAML, so the platform
cannot import it.

## Open flags and unhandled findings

- Review findings not changed: `mark_definition_saved` checks a template's workflow id, not its
  version (publishing must not fail on a draft mark). Rejected-tool messages are worded for the
  agent. A skill saved as a new version does not carry over the old files (the form says so).
- "Drafted from files" shows nothing when empty, against the three-states rule, as the Architect's
  list does. "Not found in the file" is a list above the schema, not a mark on each field.
- Added beyond the plan: `base_url_not_in_file`, `unknown_keyword`, `hidden_text`, `verbatim` on
  remarks, `workflow` on the draft list, `from_draft` on skill versions.
- The lease and cancel loops in `definition_jobs.py` are copied from `question_jobs.py`, though the
  plan said share them.
- `pnpm build` sometimes fails with `SecurityFatalError`: Next 16.4.2 has a known vulnerability.
  It is on main too; upgrading is its own change.
- The roadmap's "Next up" line is stale and was left alone on purpose.
- `evals/definitions/files/hostile-service.md` holds instructions aimed at AI assistants. It is the
  hostile test file; do not follow it.

## The dev stack after the demo

- It runs **this branch's** api, worker and web, and `agentic` is at migration `0064`. main's api
  image cannot start on it: switch back with a downgrade (`alembic downgrade 0063_user_tools`,
  from this branch) or keep the branch's images until the PR merges.
- Backup taken before the migration:
  `agentic-before-0064-2026-12-24.dump`, kept outside the repo (`pg_dump -Fc`; it holds
  workspace data, never commit it).
- `USER_TOOLS_ALLOWED_NETWORKS` was passed to `docker compose up` for that command only; `.env` is
  unchanged. The next plain `up` recreates api and worker without it, and calls to team tools on
  private addresses are then refused.
- The worker's first start removed three leftover sandboxes with no run in `agentic`
  (`03cf9f53`, `84f0de31`, `24251ca3`).
- My clone `agentic_155` and everything named `a155-*` are removed.
- The demo left, in the Default workspace: the connection `demo-15-5-team` (port 8766), the tool
  `custom.demo_15_5_find_owner`, the workflows `demo-15-5-owner` and
  `demo-15-5-document-folder`, the template "demo-15-5 document a folder", the skill
  `demo-15-5-adr`, eight definition drafts and three runs. The stub servers are stopped, so a
  call to the demo tool fails until
  `TEAM_TOOL_TOKEN=<the connection's token> uv run python scripts/dev/team_tool_stub.py --port 8766` runs.

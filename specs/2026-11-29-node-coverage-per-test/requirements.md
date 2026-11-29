# Node coverage and per-test results

Roadmap phase: 13.11
Branch: plan/13.11-node-coverage-per-test

## Context

13.4 added coverage of the changed lines and fail-to-pass to the evidence pack, but only for Python and .NET. A Node module answers `coverage is not measured for node yet` and `per-test results are not read for node yet`, so on a Node repo every criterion is `unchecked`, the criteria check is `error` and the gate pauses for a person with nothing proven. 13.10's verify step has the same gap: a Node module's features stay `not_checked`. 13.11 closes it for the three runners 13.3 already recognises (Jest, Vitest, `node:test`).

It builds on:
- **13.3, `build.test` for Node**: the runner comes from the `test` script of `package.json`, the tests run in a job with no network, and counts come from the runner's own summary. 13.3's findings never ran it on a real Jest, Vitest or `node:test` repo; 13.4 left that too.
- **13.4, the contract**: `select`, `coverage` and `on: "base"` on `build.test`, `cases` and `coverage` on each check, the criterion id regex, `changed.source_changes` and `is_test_path` (which already knows `*.test.ts`, `*.spec.js` and `__tests__/`), the overlay of the change's test files on the base (`agentic_tools.tree.overlaid_tree`), the states and the send-back. The engine and the gate need no new shape.
- **13.10, features**: graded from the same `cases`, so a Node build gets them with no engine change.

It unblocks SDD and long-running builds on Node repos with checks on, and the Node part of 16.1 (fix an issue: its new test must fail before the fix).

What drives the design:
- **Principle 2 (safe by construction)** and **lessons 10 and 14**: a test runner is built on a run, not on its documentation. The spike runs every runner, flag and coverage tool for real, offline, before the contract is fixed.
- **Principle 5 (repo content is data)**: test names, file paths and the reports are repo output; reports are read after a marker, capped, and parsed with no code execution.
- **Principle 8 (truthful numbers)**: coverage counts files the tests never imported, as 13.4's `--source=.` does for Python; a changed file nobody imports is uncovered, not missing.
- **tech-stack, Build tools (13.2 to 13.4)**: no repo code runs while the network is up; reasons are fixed phrases; anything the image adds is pinned and checked against its hash, as coverage.py's wheel is.
- **tech-stack decisions log, "Test results are read from where the runner writes them"**: no reporter package is installed into the repo. 13.11 uses the runners' built-in reporters and a coverage tool that lives in the image.

## Scope

### In scope

- **Per-test results from the runners' built-in reporters**, written to a file in the work copy and printed after a marker, as pytest's JUnit is:
  - Jest: `--json --outputFile=<file>`;
  - Vitest: its `json` (or `junit`) reporter beside the default one;
  - `node:test`: the `junit` reporter to a file beside the `spec` reporter.

  The spike picks each flag set and confirms the console summary 13.3 parses is still printed. Every test's `name` (Jest's and Vitest's full name, `describe` titles included), `file` and `status` become `cases`, with `ids` from 13.4's regex.
- **Flags reach the runner through the repo's test script**, appended by the package manager (`npm test -- …`, `pnpm run test …`, `yarn run test …`, `yarn4 run test …`), so the repo's own pre-steps, environment and flags still apply. This works when the `test` script is a plain call of one of the three runners (one command, no `&&`, `;` or `|`, possibly after `cross-env`-style env assignments if the spike shows they are safe). Any other script still runs and is still counted, but its `cases` stay empty with a new fixed reason, `per-test results need a test script that runs jest, vitest or node --test`, so its criteria are `unchecked` and reach a person.
- **Coverage of the changed lines**, read from an Istanbul `coverage-final.json` (one parser for every source):
  - Jest: its built-in coverage (`--coverage --coverageReporters=json`, the repo's `coverageProvider`);
  - Vitest: the repo's own provider (`@vitest/coverage-v8` or `@vitest/coverage-istanbul`) when it has one;
  - `node:test`, Vitest without a provider, and any other test script: **c8**, pinned in the sandbox image, wrapping the test command (`c8 --reporter=json …`).

  Each run includes the changed source files even when no test imports them (Jest `--collectCoverageFrom`, Vitest `coverage.include` with `all`, c8 `--all --include`), so they count as uncovered. Lines map back to the source through source maps (TypeScript included); the spike checks it for `ts-jest`, Vitest and `node:test` with type stripping. A run where no source could be measured is `coverage could not be measured`.
- **c8 in the image**: a pinned c8 installed in its own Dockerfile stage from a committed `package-lock.json` (every dependency checked against its `integrity` hash), on the job's path but never in the repo's `node_modules`. Its size is noted.
- **The base run on Node** (`on: "base"`): only the tests that name a selected id, through the runner's name filter (Jest and Vitest `-t`, `node:test` `--test-name-pattern`). A test file that cannot load on the base (an import of a symbol the base lacks) leaves its tests unreported, so they fail before (lessons 15). The spike checks what each runner reports for it.
- **The fixed reasons `coverage is not measured for node yet` and `per-test results are not read for node yet` go away** for Jest, Vitest and `node:test`; a script that is none of them gets the new reason above for cases, and c8 for coverage.
- **13.3's leftover**: `build.test` run for real on a Jest, a Vitest and a `node:test` repo (JavaScript and TypeScript, npm and pnpm) to confirm 13.3's count parsing, with the Docker fixtures 13.3 never wrote. What fails is fixed here, with a lessons entry if it reached a real run.
- **SDD instructions**: the spec writer, tasker, lead and engineers get a Node example of a test named with its criterion id (`it("AC-001 rejects an empty title", …)`, `test("AC-001 …")`), beside the Python and .NET ones. This changes what agents receive, so the phase needs a real run (lessons 1).
- **Specs and docs**: tech-stack (Build tools: Node's flags, cases and coverage sources; Sandbox: c8; Long-running build: Node features are graded; decisions-log rows), the roadmap (13.11's plan link), `docs/security/security-model.md` if c8 changes what runs in a job, `CHANGELOG.md`.

### Out of scope

- Reporter or coverage packages installed into the repo: the decisions log rules it out.
- Mocha, AVA, Jasmine, Playwright test and other runners: their counts stay as 13.3 reads them (exit code only), and c8 gives them coverage, but no per-test results. A later runner phase if a repo needs it.
- Per-test results for compound test scripts (`tsc && jest`): the new fixed reason, not a guess at which command is the runner.
- Bun and Deno: not in the image (13.2).
- Go, Rust and Java: no test runner yet.
- Web changes beyond tests: the evidence strip already shows coverage and criteria whatever the ecosystem.
- Turning `checks` on by default in the SDD templates.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Runners | Jest, Vitest and `node:test` | Chosen in the interview: the three 13.3 recognises. Leaving `node:test` out would keep Node's own runner reaching a person. |
| Per-test results | The runners' built-in reporters, to a file printed after a marker | No package in the repo (decisions log, 13.3). Each runner ships a machine-readable reporter. |
| Coverage source | The runner's own when it has one built in or the repo has the provider (Jest, Vitest with a provider); otherwise c8 pinned in the image | Chosen in the interview: wider reach than runner-native alone, as coverage.py's wheel does for Python. One Istanbul JSON parser for all of them. |
| How flags reach the runner | Appended to the repo's `test` script through the package manager; only a plain call of one runner gets per-test results | Chosen in the interview. The repo's own script (pre-steps, env, config) is what "its tests" means; running the binary directly could test something else. A compound script gets a fixed reason instead of a guess. |
| Files nobody imports | Included in coverage from the changed source files | Principle 8, and the same rule as Python's `--source=.` in 13.4. |
| A test that cannot load on the base | Fails before (not reported passed) | Lessons 15, unchanged from 13.4. |
| Order of work | Spike first (`findings.md`), then the image, the tool, the instructions and the specs, in one PR | Chosen in the interview. Lessons 10 and 14. |
| Real run | An SDD run with `checks` on, on a Node repo, with **GitHub Copilot**, read step by step in the console | Chosen in the interview. Copilot is a real provider since Milestone 8 (lessons 1). |

## Open questions

- **Vitest without a provider under c8.** Vitest transforms files in memory; whether c8 maps its V8 coverage back to the source lines is for the spike. If it does not, a Vitest repo without `@vitest/coverage-*` gets `coverage could not be measured`, and the decisions log says so.
- **`node:test` coverage.** The default is c8 (stable, one tool for every non-Jest case). Node 22's `--experimental-test-coverage` with the `lcov` reporter is the alternative if c8 misses the child processes `node --test` starts.
- **Flags after `node --test`'s file patterns.** If Node does not read options placed after the patterns, the reporter flags go through `NODE_OPTIONS` instead (if Node allows them there). The spike decides.
- **Env assignments in the script** (`cross-env NODE_ENV=test jest`, `NODE_OPTIONS=… vitest run`). The default treats them as a plain call; the spike confirms the appended flags still reach the runner.
- **Which repo the real run uses.** A small Node repo the GitHub App is installed on, with Jest or Vitest, TypeScript, and a request with two or three acceptance criteria. To be picked before the run.

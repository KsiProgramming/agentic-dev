# Plan: Node coverage and per-test results

One PR, in this order. Each group leaves the tree working: until group 3 lands, Node modules keep 13.4's fixed reasons.

## 1. Spike on real repos (`findings.md`)

Run in the current sandbox image, restore on the npm registry network and tests on `none` (lessons 10 and 14). Sample repos: Jest (JavaScript, and TypeScript with `ts-jest`), Vitest (TypeScript, with and without `@vitest/coverage-v8`), `node:test` (JavaScript, and TypeScript with type stripping); npm for all, pnpm for at least one.

- [ ] 13.3's leftover first: run today's `build.test` on each repo and check its counts and failures against the runner's real summary. Fix what fails, with a lessons entry if it shows a gap.
- [ ] Per-test results, per runner:
  - the flag set that writes the report to a file while the console summary 13.3 parses is still printed (Jest `--json --outputFile`, Vitest `--reporter=default --reporter=json --outputFile.json=…` or `junit`, `node:test` `--test-reporter=spec --test-reporter-destination=stdout --test-reporter=junit --test-reporter-destination=…`);
  - whether flags appended after `node --test`'s file patterns are read, else whether `NODE_OPTIONS` accepts them;
  - the test's full name (`describe` titles), its file, its status, and skipped and todo tests.
- [ ] Appending through each package manager: `npm test -- …`, `pnpm run test …`, `yarn run test …`, `yarn4 run test …`, on scripts with `--ci`, `run`, an env assignment and `cross-env`. Write down which script shapes count as "a plain call of one runner".
- [ ] Coverage, per source:
  - Jest `--coverage --coverageReporters=json --collectCoverageFrom=<changed file>` with the `babel` and `v8` providers;
  - Vitest with the repo's provider (`--coverage.enabled --coverage.reporter=json --coverage.all --coverage.include=…`);
  - c8 (`--reporter=json --all --include=…`) around `node --test`, around Vitest with no provider, and around a script that is none of the three;
  - for each: the paths in `coverage-final.json` (absolute in the work copy?), TypeScript lines mapped back to the source, a changed file nobody imports counted as uncovered.
- [ ] The base run: the name filter of each runner (`-t`, `--test-name-pattern`) with ids in their spellings, and what each reports for a test file that imports a symbol the base lacks.
- [ ] c8 in the image: the version, its dependency tree, its size, and whether it runs offline from `/opt/build/c8`.
- [ ] Id matching: 13.4's regex on real Jest, Vitest and `node:test` full names (`AC-001 rejects an empty title`, `title > AC-001 …`).
- [ ] `specs/2026-11-29-node-coverage-per-test/findings.md`: each choice, what it rests on, verified or not. Decisions-log rows.

## 2. c8 in the sandbox image (`packages/sandbox`)

- [ ] `packages/sandbox/c8/package.json` and `package-lock.json`: c8 pinned, every dependency with its `integrity`.
- [ ] A `c8` stage in `packages/sandbox/Dockerfile` (`npm ci --omit=dev --ignore-scripts` on the lock, from the Node stage), copied to `/opt/build/c8` with a `c8` link on the path; a comment with the version and size, as coverage.py's.
- [ ] Check git sees the new directory (lessons 12).
- [ ] Rebuild the image locally; `c8 --version` with no network.

## 3. `build.test` for Node (`packages/tools`)

- [ ] `agentic_tools.build.tests`:
  - `node_runner` also says whether the script is a plain call of one runner (the shapes from the spike);
  - `node_script(plan, runner, options, changed)`: the package manager's test command with the runner's reporter flags appended, the name filter for `base`, the coverage flags or the c8 wrapper for `coverage`, then the report and the coverage JSON printed after their markers;
  - `parse_jest_json` (Jest, and Vitest if the spike picks its JSON) and `parse_junit` reused for `node:test`, into `cases`;
  - the new fixed reason `per-test results need a test script that runs jest, vitest or node --test`; `NO_NODE_COVERAGE` and `NO_NODE_CASES` removed from the runner.
- [ ] `agentic_tools.build.changed`: `parse_istanbul(text)` into the same per-file executable and covered lines as `parse_coverage_json` (a statement's start line to its end line counts as executable; covered when its count is above zero), with paths made relative to the work copy. Read with `json`, capped in size.
- [ ] `agentic_tools.build.runner`: Node's branch calls `node_script`, splits the output at the markers, and fills `cases`, `coverage` and their reasons the way the Python branch does. With `base`, a run whose report is missing is `test run failed`, as for pytest.
- [ ] `schemas/tests.v1.json` regenerated if a description changes (the shape does not).
- [ ] Unit tests in `test_build_test.py` and `test_build_coverage.py`, on reports captured in the spike: each runner's cases, skipped and todo, Istanbul with absolute paths and a file never imported, a compound script, caps, and the scripts built for each package manager.
- [ ] Docker tests in `test_build_coverage_docker.py` (or a new `test_build_node_docker.py`): a Jest, a Vitest and a `node:test` fixture repo, each with a change run (`select` and `coverage`) and a base run where a new test cannot load.

## 4. Engine and SDD instructions (`packages/engine`)

- [ ] `agentic_engine.templates.sdd`: the spec writer, tasker, lead and engineer instructions add a Node example of a test named with its id (`it("AC-001 rejects an empty title", …)`). Tests assert what each agent receives (lessons 1).
- [ ] `test_evidence_criteria.py` and `test_features.py`: a Node module's cases and coverage give `proven`, `untested`, `not_proven` and graded features, as Python's do; the Node-reason cases now test the compound-script reason.
- [ ] `agentic_engine.features` docstring: drop "until 13.11".

## 5. Web

- [ ] `evidence-strip.test.tsx`: a Node pack (runner `jest`, coverage and criteria) renders as Python's; the compound-script reason renders as an `unchecked` criterion's why. Replace the tests of the old Node reasons.
- [ ] No component change expected; if one is needed, read `specs/design-language.md` and `web/AGENTS.md` first.

## 6. Specs, docs and the real run

- [ ] tech-stack:
  - Tool layer → Build tools: Node's flags, where its cases and coverage come from, the plain-call rule and the new reason; remove the Node reasons from 13.4's line;
  - Sandbox: c8, its version and size;
  - Long-running build: Node features are graded;
  - decisions-log rows (coverage sources, flags through the script, c8 in the image).
- [ ] roadmap: 13.11's plan link.
- [ ] `docs/security/security-model.md`: c8 runs inside the offline test job, from the image.
- [ ] `CHANGELOG.md` under `## [Unreleased]`.
- [ ] The real run on Copilot (see validation). Anything it finds goes into `specs/lessons.md` in this PR.

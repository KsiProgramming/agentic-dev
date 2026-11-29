# Findings: Node coverage and per-test results (13.11)

What the spike ran, what each choice rests on, and what is **not verified**. Run on the host's
Node 26 with npm, and the c8 stage and the `node:test` job in the real sandbox image (Node 22.16,
network `none`). Lessons 10 and 14: nothing below is from documentation alone unless it says so.

## Verified by running

| Choice | Run | Result |
|---|---|---|
| Jest per-test results | `jest --json --outputFile=r.json` (29.7) | The console summary 13.3 parses is still printed. `testResults[].assertionResults[]` has `fullName` (`describe` titles included), `status` (`passed`, `failed`, `pending`, `todo`) and the file in `testResults[].name` (absolute). A suite that cannot load has no assertions. |
| Vitest per-test results | `vitest run --reporter=default --reporter=json --outputFile.json=r.json` (3.2) | Same JSON shape as Jest's (`fullName`, `status` incl. `skipped`, `todo`); the default reporter's summary is still printed. One parser reads both. |
| `node:test` per-test results | `node --test --test-reporter=spec --test-reporter-destination=stdout --test-reporter=junit --test-reporter-destination=r.xml` | The spec summary (`ℹ tests N`) is printed and the JUnit file written. A test's name is only its own title (`describe` is a nested `<testsuite>`), and **a file with only top-level tests has no `<testsuite>` at all**, only `<testsuites><testcase>`: `parse_junit` accepts that (found by the Docker test). |
| Flags after `node --test`'s patterns | `node --test m.test.js --test-reporter=junit …` | **Not read.** So for `node --test` the flags are put right after `node --test` in the script text, and the script runs through `sh`; Jest and Vitest get them appended through the package manager. |
| Jest coverage | `--coverage --coverageReporters=json --coverageDirectory=… --collectCoverageFrom=<file>` | `coverage-final.json` (Istanbul) with **absolute paths**; a function's statement spans its lines. |
| Vitest coverage | `--coverage.enabled --coverage.reporter=json --coverage.include=<file>` with `@vitest/coverage-v8` | Istanbul JSON, absolute paths, TypeScript lines mapped to the source. **Nothing is written when a test fails** unless `--coverage.reportOnFailure` is added. `--coverage.all` is not passed: it is the default in 3.x and removed in 4. |
| c8 around `node --test` | `c8 --reporter=json --all --include=m.js` (10.1.3) | Istanbul JSON; the real Docker run counted 6 changed lines, 5 covered, line 8 uncovered, as counted by hand. A file nobody imports is listed with every statement at 0. |
| **c8 around Vitest with no provider** | same flags around `npm test` | **Rejected.** Every statement reads 0 although the tests ran (Vitest evaluates modules in workers, in memory). Reporting that would be a false 0%, so such a module gets `coverage could not be measured`. |
| c8 in the image | `npm ci --omit=dev --ignore-scripts` from a committed lock (85 packages, each with `integrity`) | c8 10.1.3, 9.4 MB, `c8 --version` runs with `--network none`. |
| Jest `-t` name filter | `-t "AC-001"` | Runs only matching tests; the rest are reported skipped. |
| Base run, `node --test` | Docker test: a test file that `require`s a symbol the base lacks | The file fails to load, its test is not reported as passed (fail before, lessons 15). |

## Not verified (said so, not guessed)

- Jest with `ts-jest`, Vitest with `@vitest/coverage-istanbul`, `node:test` with type stripping, pnpm,
  yarn 1 and yarn 4: the flags are appended the same way and the scripts are unit-tested for each
  manager, but only npm ran for real (Jest and Vitest on the host, `node:test` in the image).
- Jest and Vitest in the image's Docker test: they need a lockfile and the registry; not written.
- Vitest 4 and Jest 30 flags.
- `cross-env` and env assignments before the runner count as a plain call; the appended flags go
  to the end of the script, so they reach the runner, but this was not run through `cross-env`.
- c8 around a compound script that starts child processes other than node.
- 13.3's leftover (counts of each runner's summary on real repos): Jest, Vitest and `node:test`
  summaries read correctly on the spike repos; the whole matrix (JavaScript and TypeScript, npm and
  pnpm) did not run.
- The real run on Copilot (see validation). It needs a stack, a provider and a repo; the phase is
  not marked done by this PR's tests alone.

## Decisions

- Plain call of one runner (no `&&`, `;`, `|`, redirection, substitution; env assignments,
  `cross-env`, `npx` allowed) gets per-test results; anything else keeps its counts and gets
  `per-test results need a test script that runs jest, vitest or node --test`.
- Coverage: Jest and Vitest-with-provider natively; `node:test` and any other script under c8;
  Vitest without a provider, and Jest or Vitest in a compound script: `coverage could not be
  measured`.
- `node --test` is the one runner that does not go through the package manager: `pretest` hooks
  are not run for it.

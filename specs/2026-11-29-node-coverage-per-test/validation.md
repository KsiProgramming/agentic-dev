# Validation: Node coverage and per-test results

## Done when (from roadmap)

> An SDD run on a Node repo shows its coverage at the gate and its criteria proven by fail-to-pass

## Automated checks

- [ ] `packages/tools`, unit (`uv run pytest` from the package):
  - each runner's report parsed into `cases` (full names with `describe` titles, file, status, skipped and todo), on output captured in the spike;
  - Istanbul JSON into changed-line coverage: absolute paths, a TypeScript file, a changed file no test imports counted as uncovered, a statement spanning lines, caps;
  - the script built for npm, pnpm, yarn 1 and yarn 4, for a change run (cases and coverage), a base run (name filter, no coverage) and c8 around a script that is not one of the three;
  - a compound script gives the new fixed reason and no cases; the old Node reasons are no longer returned;
  - 13.3's count parsing still passes on its existing cases.
- [ ] `packages/tools`, Docker (real job containers, network `none`) on a Jest, a Vitest and a `node:test` fixture repo:
  - the change run returns `cases` with ids and `coverage` whose changed, covered and uncovered lines match counts made by hand;
  - the base run with the change's test files laid over it reports a linked test that cannot load as not passed;
  - a Vitest repo with no coverage provider is measured by c8, or gets `coverage could not be measured` if the spike rules c8 out there.
- [ ] `packages/engine`: criteria and features from a Node module's cases (`proven`, `untested`, `not_proven`, `unchecked` for a compound script); SDD agents receive the Node naming example (what each agent receives, lessons 1).
- [ ] `packages/sandbox`: the image builds; `c8 --version` runs with no network; the lock's integrity check fails on a tampered tarball.
- [ ] `web`: `pnpm lint && pnpm typecheck && pnpm test` (evidence strip with a Node pack).
- [ ] Lint and types for the Python packages (`ruff`, `pyright`); the schemas are regenerated and unchanged in shape.
- [ ] `git status --short` lists `packages/sandbox/c8/` and every new file (lessons 12).

## Manual / demo checks

- [ ] The spike's `findings.md` records each runner, flag set and coverage source as run, with what is not verified.
- [ ] `build.test` on a real Jest, a real Vitest and a real `node:test` repo gives the same counts as the runner's own summary.
- [ ] **Real run on GitHub Copilot**: an SDD run ("Build from a spec file", or from a Jira issue) with `checks` on, on a small TypeScript Node repo with Jest or Vitest and two or three acceptance criteria:
  - read step by step in the console's Activity tab: the tasker gives each criterion a test task, the engineers name each test with its id in the runner's style;
  - the evidence step runs the change and the base, and the gate's strip shows a Coverage tile with a percentage of changed lines and a Criteria tile with every criterion proven, each linked test failing (or not loading) before and passing after;
  - if a criterion is not proven or coverage is under the threshold, the writer's next input holds `## Criteria` or `## Coverage` and the next pass fixes it;
  - what goes wrong goes into `specs/lessons.md`.
- [ ] Look at the gate at 375 and 1440 px, light and dark.

## Merge criteria

- [ ] All checks above pass in CI.
- [ ] tech-stack, roadmap (plan link), security model and `CHANGELOG.md` updated in this PR.
- [ ] No repo text, path or report content reaches an agent except under the fixed headings, capped.
- [ ] The c8 stage is pinned and checked against the lock's hashes; nothing is installed into a repo's `node_modules`.
- [ ] The PR says the real run was on Copilot and links its run id.

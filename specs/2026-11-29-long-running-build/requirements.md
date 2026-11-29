# Long-running build

Roadmap phase: 13.10
Branch: plan/13.10-long-running-build

## Context

Some work is too big for one agent context: a whole feature set, a migration. On work like that, one agent declares victory early or leaves half-done work that nobody wrote down. Anthropic's long-running agent harness keeps the progress outside the model instead: a feature list, a smoke test and a progress log, plus a fresh agent for each slice of work. The idea is "Long-running agents with progress artifacts" in `ideas.md`, promoted to 13.10.

Milestone 8 is done, so the next unplanned phase is the first one left in Milestone 13. The roadmap's "Next up" line still names Milestone 8 and needs its own PR. 13.10 builds on what Milestone 13 already has:

- `loop` (1.9) and a writer committing to one branch on every pass;
- run artifacts (4.3);
- `build.test` with `select` and per-test results (13.3, 13.4);
- frozen files through `start_from` (13.5);
- job containers and package egress (4.8, 13.2);
- saved branches and the checkpointer (12.2, 1.3), so a long run survives a worker restart;
- circuit breakers (13.7), which also apply to long runs.

Three gaps stop this pattern from working today:

- **A loop runs at most 5 passes.** `PLATFORM_POLICY.loop_iterations` is 5, and a ten-feature build needs more.
- **Agents have no shell.** "Runs the smoke test" has to be the engine's job, in a job container.
- **Nothing stops a coder from grading itself.** Principle 2 says the engine enforces limits, not the graph, and "Protect the grader" (13.5) says the judge is out of the writer's reach.

**What this unblocks:** large SDD builds, the dependency-upgrade template (16.2) and other multi-session work. Per-feature progress also gives evals (Milestone 17) a natural score.

## Scope

### In scope

- **A features loop.** `loop.features` holds the artifact (`features.json`), the writer it grades (`node`) and the smoke script (`smoke`, default `init.sh`). The loop has its own pass cap, separate from `loop_iterations`. It ends when every feature passes, when its pass cap is reached or when the run's budget (3.3) is spent.
- **`features.json`** (`schemas/features.v1.json`) is a run artifact. Each feature has `id` (`F-001`), `title`, `description`, `passes` and `tests` (the test ids that prove it). An initializer agent writes the first version as its typed output. After that, only the engine's verify step writes new versions. The coder reads it through `artifacts.read` and has no way to write it.
- **Initializer, test first.** In one writer step, the initializer commits `init.sh` and at least one test per feature (with the feature id in the test's name), and answers `features.json`. A gate then shows the features, `init.sh`, the tests' diff and the baseline (see "Verify step" below). After approval, the initializer's files are frozen for the coder through `start_from` (13.5): the coder can read them but not change them.
- **Verify step.** The engine runs it, never an agent. It runs after the initializer (the baseline) and after every coder pass:
  1. a restore;
  2. `init.sh` with no network, in a job container;
  3. `build.test {node, select: <feature ids>}`.

  A feature passes when one of its tests passes on the coder's branch and did not pass at the baseline (13.4's fail-to-pass rule, lessons 15). A feature that passed and then fails goes back to `passes: false` and is shown as Regressed. At the baseline, a feature with no test, or with a test that already passes, sends the initializer back, as a 13.3 check does (lessons 13).
- **Coder pass.** Each pass starts a fresh agent on the coder's one branch. Its input holds:
  - the current `features.json`;
  - `progress.md`;
  - the git log of its branch, capped;
  - the last smoke result;
  - the one feature to work on. The engine names the first failing feature. After `max_attempts` passes without it passing (default 3), that feature is marked Stuck and the engine names the next one.
- **`progress.md`** is a run artifact the engine keeps up to date: each pass's answer and that pass's verify result. It stays out of the PR.
- **Events and API.** Each verify step writes a `features_checked` event: `{loop, pass, smoke, features: [{id, title, state, tests, first_passed_at_pass}]}`. The states are `passing`, `failing`, `regressed`, `stuck` and `not_checked`. `GET /runs/{id}` returns the latest feature summary.
- **Console Features view.**
  - The loop's step shows a `StatStrip`: features passing (N of M), passes used against the cap, and cost.
  - Under it is a list of features with `StatusBadge`s and the pass where each first passed, so the console shows progress by feature, not one step per pass.
  - Each pass stays one click away.
  - The view has the three states (loading, empty, error).
- **Template.** "Long-running build":
  - input: the request, or a spec file (7.7);
  - initializer → gate → features loop (coder) → evidence gate (13.3) → `github.openPR`.
- **Validation.** The new issues are `features_invalid` (bad `features` block, `node` not a writer in the body, `smoke` not a plain relative path), `features_without_frozen_tests` (the coder does not `start_from` the initializer) and `features_cap_exceeded`. A coder that names `features.json` in `writes` is refused.
- **Languages.** Grading works for Python and .NET, where `build.test` reads per-test results. A Node module's features read `not_checked`, with the reason `per-test results are not read for node yet`, until 13.11. The smoke test works on Node and Python.

### Out of scope

- Per-test results and coverage for Node: 13.11.
- A branch or commit trailer per pass: trailers are 14.1; the coder keeps one branch.
- Letting the coder choose its own feature, and running features in parallel (several coders): later, if real runs show the need.
- Mutation scores, and "passes k times in a row": these stay in `ideas.md`.
- A ten-feature real run: the ten-feature "Done when" is shown on the fake runtime. The real run is small (see Decisions).

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Who sets `passes: true` | The engine's verify step, from `build.test` results | "Only the verification node may set `passes: true`". A deterministic judge outside the writer's reach (principle 2, 13.5) |
| Where `features.json` lives | A run artifact (4.3), not a repo file | The coder has no tool that writes artifacts, so nothing needs protecting. Kept out of the PR. A repo file under `protect.allow` would need a gate after every verify pass |
| Who writes the tests | The initializer, approved at a gate, then frozen for the coder (`start_from`) | Whoever writes the tests controls the grade. Uses 13.5 as it is (user's choice) |
| What "passes" means | A linked test passes on the change and did not pass at the baseline | 13.4's fail-to-pass rule. A test that already passes proves nothing (lessons 15) |
| Pass cap | A new policy limit, `feature_passes` (platform ceiling 100), checked instead of `loop_iterations` for a features loop | Ten features with retries need more than 5 passes. The budget stays optional (mission), so a hard cap always applies |
| Smoke test | The engine runs `init.sh` in a job container with no network, after a restore | Agents have no shell. Same hardening as `build.*` (13.2): no repo code runs while the network is up |
| Which feature a pass works on | The engine names the first failing feature. `max_attempts` (default 3) then marks it Stuck | Deterministic, easy to show and to test. Prevents a loop stuck on one feature |
| Real run | A real run on a real provider, Claude or Copilot (user's choice), of a small build (3 to 4 features) on a small Python repo, with a budget set, read step by step | Lessons rule 1. Copilot is a real provider since Milestone 8. Rule 1's wording ("with Claude") is updated in this PR |
| Order of work | Engine first (spec, verify, loop, template), then the console view | User's choice. The UI reads events that exist by then |

## Open questions

- Whether a baseline send-back reuses `GateEvidence` with a new `features` check, or the features loop's own pre-gate step. Decide in group 2 of the plan, whichever keeps lessons 13's pass count in one place.

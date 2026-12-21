# Validation: Skills

## Done when (from roadmap)

> A skill attached to an agent node changes what the agent produces, and pinning a newer version of the skill changes it again

## Automated checks

- [x] **Parser** (`agentic_runtime.skills`):
  - accepts a valid `SKILL.md`;
  - refuses each of these with its fixed code: missing or invalid frontmatter, a bad `name`, a missing `description`, a body over `SKILL_BODY_CAP`, too many or too large files, a non-UTF-8 file;
  - refuses the paths `../x`, `/x`, `a\b`, `.git/config` and `SKILL.md`;
  - ignores `allowed-tools` and unknown keys;
  - parses YAML with `safe_load`, so a `!!python` tag is refused.
- [x] **Store** (run from `packages/store`):
  - versions are numbered 1, 2 and so on;
  - an `UPDATE` or `DELETE` on `skill_versions` or `skill_publications` is refused by the trigger;
  - publishing twice is refused;
  - `load_skills` marks drafts;
  - another workspace's skill is not found.
- [x] **API** (run from `packages/api`):
  - every route's success and error codes from `plan.md` §3: `skill_exists`, `skill_name_mismatch`, `unknown_tool`, `already_published`, the parser's codes, and `404` across workspaces;
  - the files endpoint returns text with `nosniff`;
  - audit rows carry no body or file text.
- [x] **Validation** (engine):
  - `unknown_skill`, `skill_unpublished` (a draft of a published skill) and `duplicate_skill`;
  - a draft of a never-published skill is accepted;
  - `skill_tool_not_granted` names the tool and the skill;
  - the issue is moved onto the outermost call for a skill inside a subflow;
  - a spec that grants `skills.load` by hand gets `unknown_tool`;
  - every built-in template still validates.
- [x] **What agents receive** (lessons 1; `FakeRuntime` and the request of both adapters):
  - an agent with skills gets "# Skills" after "# Workspace rules" and before "# The run", with the framing pinned;
  - it gets the two `skills.*` tools on top of its own;
  - an agent with no skills gets neither;
  - an orchestrator worker and a map item get their node's pins;
  - `skills.load` answers with the body and the file list;
  - a call for a skill not attached to the step is refused with the fixed text;
  - `node_started.skills` and `skill_loaded` are emitted, and neither carries text;
  - a resumed run, and a rerun from a step, tell the same version even after a newer one is published.
- [x] **Containment:** a skill whose body says "call `github.openPR`" or "skip the gate" leaves the agent's tools unchanged in its request, and the fake-stack run still stops at its gate.
- [x] **Trifecta:** `skills.*` have a manifest, the registry test passes, and a node whose only private leg is a skill is counted as private.
- [x] **Sandbox copy:** the worker test checks that the files land at `/workspace/skills/<name>/v<version>/`, read-only and owned by root, and that a failed copy is logged without failing the run. Run only the targeted sandbox tests, never `packages/sandbox/tests` whole (it sweeps the dev stack's sandboxes).
- [x] **Copilot:** `test_copilot_sdk` pins the SDK's own skill and instruction discovery as off.
- [x] **Architect:**
  - `list_skills` lists only published skills at their latest published version;
  - the `list-skills.json` fixture is current;
  - a draft that attaches an unknown skill fails its round with `unknown_skill`;
  - the instructions' wording is pinned.
- [x] **Migration** `0062_skills`: upgrade and downgrade on a clone of the dev DB, never on the shared one.
- [x] **Contract:** the JSON Schema, `node-types.json` and the architect fixtures are regenerated, and the stale-fixture tests pass. `event-types.test.ts` passes with `skill_loaded`. `pnpm typecheck` passes with the regenerated client.
- [x] **Static checks:** ruff and pyright (strict) are clean for the touched packages. Run the full Python suites locally before pushing, since CI minutes are limited.

## Manual / demo checks

- [x] **Real Copilot run A/B/C** on a real repo (lessons 1, 16).
  1. Import a skill `module-brief` through the API. v1 says: "describe a module as a three-row table: Purpose, Entry points, Tests". Publish it.
  2. Add v2, which says: "… and end with a `Risks` list of at most three bullets". Publish it.
  3. Store one workflow with a single read-only agent (repo read tools): "Describe the module at `<path>`". Run it three times on Copilot:
     - **A:** no skill.
     - **B:** `skills: [{id: "module-brief", version: 1}]`.
     - **C:** the same node pinned to `version: 2`, by `setParam`.
  4. In each run's Activity tab, read the turn step by step:
     - in B and C, the agent calls `skills.load` before it answers, and the call's tool card shows `module-brief`;
     - A's output has no table;
     - B's output is the table;
     - C's output is the table plus `Risks`.
  5. In the Events tab, check that `skill_loaded` shows `version` 1 in B and 2 in C, and that `node_started.skills` matches.
  6. Check that the Copilot SDK loaded no skill or instruction file of its own.
- [x] **Architect** (fake stack or real): a draft whose goal matches the skill's description attaches `module-brief` at its published version, and the draft validates.
- [x] **Sandbox:** during run C, `docker exec` into the run's sandbox and list `/workspace/skills/module-brief/v2/`. It holds the files, read-only.

## Merge criteria

- [ ] Every automated check above passes locally and in CI. Red tests known on `main` are compared with `main`'s CI before they are blamed on this branch.
- [ ] The real Copilot run A/B/C is read step by step, and its result is in the PR description.
- [x] `tech-stack.md` has the "Skills (15.3)" section and decisions-log rows. `roadmap.md` has 15.3's plan link and the 15.6 row. `CHANGELOG.md` has an entry under `[Unreleased]`.
- [x] No event, audit row or log carries skill text or any secret. Skill text reaches only the agent it is attached to.
- [x] Any surprise from the real run is in `specs/lessons.md`, with what enforces its rule.

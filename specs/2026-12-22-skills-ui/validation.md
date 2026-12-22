# Validation: Skills in the UI

## Done when (from roadmap)
> A tech lead imports and publishes a skill from the Skills page, attaches it to an agent node from the side panel, and the run's Activity names the skill and version the agent loaded

## Automated checks
- [ ] **API** (`cd packages/api && uv run pytest tests/test_skills.py`):
  - `GET /skills`, for a skill with v1 published and v2 a draft, gives v2 as latest and v1's description and tools under `published`. A skill never published has `published: null`.
  - `used-by` lists the nodes and versions of each workflow's latest version only, finds agents nested in loops, maps and orchestrators, and is `404` for another workspace's skill.
- [ ] **Rerun from a step:** changing `skills[0].version` to a draft, or removing a tool an attached skill needs, is refused with the skill's issue. The test fails before the fix.
- [ ] **Vitest** (`cd web && pnpm test`):
  - Reading files: folder name stripped; no `SKILL.md` or two at the root; a file that is not UTF-8 is refused, not altered; `.git` left out; caps.
  - Composing a `SKILL.md`: descriptions with quotes, colons, `#` and accents. An API test sends the same cases and gets the same description back.
  - Import: each server code appears on its part; `skill_exists` leads to a new version.
  - Edit: every untouched file is sent again unchanged; a file that failed to load blocks Save.
  - Compare: added, removed, changed and equal files; a change in tools only.
  - Version list: a draft of a skill never published reads "Draft" (lesson 26).
  - Picker: attaching pins the latest published version and grants nothing; the warning names the missing tools; "Grant N tools" is one undo step; "Use vM"; the limit of 8; a draft or unknown pin is shown and removable.
  - Activity: the same lines whether `skill_loaded` comes before or after its call; a load with no call; two loads of one skill; map items; "not loaded" only after the step ended.
- [ ] `pnpm lint && pnpm typecheck`, plus ruff, pyright and the Python suites of the changed packages. Never run `packages/sandbox/tests` as a whole on the dev stack: its sweep deletes waiting runs' sandboxes.
- [ ] **e2e** (`pnpm test:e2e`): `skills.spec.ts` follows the "Done when" path up to a workflow that validates with no issue, with no JSON typed. It also runs in CI.
- [ ] `a11y.spec.ts` finds no serious issue on the new screens. `layout.spec.ts` shows no horizontal page scroll at 375, 768 and 1440 px.

## Manual / demo checks
Use a skill folder with a `SKILL.md`, `references/template.md` and one needed tool (`repo.read_file`). v1 asks for a distinctive marker line in the answer, and v2 for a different one.

- [ ] Import the folder at `/skills`, check its contents, publish v1.
- [ ] In the builder, attach it to a read-only agent without `repo.read_file`: the warning names the tool, "Grant 1 tool" clears it, and one undo brings it back.
- [ ] **Real run 1 (Copilot, on a real repo).** Activity names `module-brief` v1 as attached and loaded, and the template file if it was read. The answer has v1's marker.
- [ ] Edit the skill in the browser, compare v2 with v1, and publish v2. The builder shows "v1 pinned · v2 available"; click "Use v2" and save.
- [ ] **Real run 2 (Copilot).** Activity names v2, and the answer has v2's marker. Run 1 still names v1.
- [ ] In both runs the Activity agrees with `node_started.skills` and `skill_loaded` in the Events tab, and no `skill_loaded` event or audit entry holds skill text.
- [ ] Used by lists the workflow, its node and v2.
- [ ] Rerun a step from its sheet: the skill field works there, and choosing an invalid pin is refused.
- [ ] Look at every new screen at 375 and 1440 px, in light and dark, with real content.

## Merge criteria
- [ ] All automated checks pass in CI, and any test not run is named in the PR (lesson 28).
- [ ] Both real runs are recorded in the PR with their run ids.
- [ ] Skill content is shown only as text or sanitised Markdown (CLAUDE.md rule 11).
- [ ] tech-stack, roadmap, `docs/integrations/skills.md` and `CHANGELOG.md` are updated in the same PR.
- [ ] Every frontend rule in `CLAUDE.md` holds, or the break is stated in the PR and in tech-stack.

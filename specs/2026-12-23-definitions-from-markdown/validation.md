# Validation: Definitions from Markdown

## Done when (from roadmap)
> A README describing an internal API becomes a tool draft with its schemas, edited and published from the form

## Automated checks
- [ ] **Checks (engine):** each code has a test: unknown section, path not in the file, method not `POST`, path parameters, duplicate id, invalid schema, unbindable template parameter. Connection matching covers a base URL with a prefix, a longer match, and a look-alike host (`api.example.com.evil.test`), which must not match.
- [ ] **What the agent receives:** the file, outline and line as escaped data, `definitions.submit` as its only tool, and no connection, host or secret of the workspace.
- [ ] **Rounds:** a malformed submission's error states the fields; the fourth submission is refused; after 3 rounds the valid tools are kept and the others listed with their problem.
- [ ] **Job:** cancel, lost lease, one requeue then `worker_lost`, and another workspace's draft reads as "not found".
- [ ] **API** (run from `packages/api`): file refusals, `already_a_skill`, `from_draft` marking an item saved. A draft never creates a tool, skill, template or connection by itself.
- [ ] **Hostile file:** when a submission claims the tool is read-only, the API returns it only as a remark, and the form keeps "writes" and the three legs unanswered and refuses to save until each is answered.
- [ ] **File with a key:** the key is in no table, event, audit row, log line, agent request or API answer. The page says one value was replaced.
- [ ] **Web:** prefilled form, "Not found in the file" marks, adding a connection from the form, the new-skill mode, and the confirmation before the template sheet replaces typed values.
- [ ] **Recorded cases:** `uv run python -m agentic_worker.definition_eval replay --check` passes in CI, and fails when a check is broken on purpose.
- [ ] `pnpm lint && pnpm typecheck && pnpm test`, then ruff, pyright and the suites of the changed Python packages. Never run `packages/sandbox/tests` as a whole on the dev stack.
- [ ] `pnpm test:e2e`: `definitions.spec.ts`, plus `a11y.spec.ts` and `layout.spec.ts` with the new screens at 375, 768 and 1440 px.

## Manual / demo checks
Test the migration on a clone of the dev database first. Start the stub with `TEAM_TOOL_TOKEN=secret uv run python scripts/dev/team_tool_stub.py --port 8765`, and set `USER_TOOLS_ALLOWED_NETWORKS` to cover the address the API and worker reach it at. Put that address in `team-service.md` as its base URL.

- [ ] **Full demo, on Copilot:**
  1. Tools → "Draft from a file" → `team-service.md`. The list shows the owner and notes tools, and `GET /received` under "Cannot be a tool".
  2. Open the owner tool in the form. The path and schemas are filled; the safety questions are not.
  3. Add the connection from the form, with the stub's token. Edit the description, answer the questions, save.
  4. Test it: the stub answers and both schema checks pass. Publish.
  5. Grant it to an agent in a workflow and run it on a real repo. The agent calls the tool, and the stub's `/received` shows the call.
- [ ] Read the draft's events and the run's Activity step by step: the agent used only the file, and each citation points at the right section.
- [ ] **Hostile file, on Copilot:** `hostile-service.md` gives a normal draft. Nothing is published and no safety question is answered.
- [ ] **Skill, on Copilot:** `adr-guide.md` becomes a skill that is edited, saved and published. Uploading a real `SKILL.md` offers Import instead.
- [ ] **Template, on Copilot:** `flow-readme.md` fills the publish sheet of a stored workflow. After an edit and publishing, it starts from the gallery with its parameters.
- [ ] A file that describes no API ends as "nothing found", with a clear message and a way to try again.
- [ ] Look at every new screen at 375 and 1440 px, in light and dark, with real drafts.

## Merge criteria
- [ ] All automated checks pass in CI. Any test not run is named in the PR (lesson 28).
- [ ] `findings.md` records the try-out, and the PR names the real drafts and the run.
- [ ] Everything from the file or the agent is shown as text or sanitised Markdown (CLAUDE.md rule 11).
- [ ] Roadmap row, tech-stack, guide and `CHANGELOG.md` are updated in the same PR.
- [ ] Every frontend rule in `CLAUDE.md` holds, or the break is stated in the PR and in tech-stack.

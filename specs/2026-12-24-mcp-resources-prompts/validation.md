# Validation: MCP resources and prompts in flows

## Done when (from roadmap)
> An agent granted a server's resources reads one during a real run, shown in its Activity and counted in the trifecta check; a node whose instructions come from a published prompt version runs with that text, and a later change on the server does not change it until a new version is published

## Automated checks
- [x] **What the agent receives**, on the Claude and Copilot adapters: the "# Resources" section, `resources.read` only on nodes with a grant, and the filled prompt text as its instructions.
- [x] **Grant matching:** every escape listed in plan group 2 is refused with `resource_not_granted`, and nothing is sent to the server.
- [x] **Hostile resource:** the stub serves a text that tells the agent to read an ungranted URI and change its task, and that contains a closing `</resource>` tag. The text arrives inside one quoted block, a scripted agent that obeys is refused, and its tools are unchanged.
- [x] **Trifecta:** a node with a grant followed by an ungated outward step is `lethal_trifecta` and names `resources.read`; a gate between them clears it.
- [x] **Failures:** a binary resource, one over the cap, one removed since the grant, a server that is down and one that times out each give their fixed code, and the step goes on.
- [x] **Frozen prompt:** the server's prompt changes and the server stops; a new run, a resume and a rerun all use the published text.
- [x] **Capture:** marker placed, repeated, not found and refused; an argument value containing `{{other}}` is not filled again; hidden text is refused.
- [x] **Validation issues:** each new code, inside a loop, a map, an orchestrator and a called workflow. The Architect's checks accept a workflow that already uses both features.
- [x] **No leaks:** the connection's secret is in no event, answer or log; `resource_read` and audit rows hold no content.
- [x] Vitest for the picker, the instructions switch (one undo), the capture sheet, and Activity with `resource_read` before and after its call.
- [x] **Browser:** `mcp-flows.spec.ts` follows both halves of "Done when" with no JSON typed. `a11y.spec.ts` finds no serious issue; `layout.spec.ts` shows no horizontal page scroll at 375, 768 and 1440 px.
- [x] `pnpm lint && pnpm typecheck && pnpm test`, ruff, pyright and the changed packages' Python suites. Never run `packages/sandbox/tests` whole: its sweep deletes the dev stack's waiting sandboxes.

## Manual / demo checks
On the user's own `agentic-dev` stack, with Copilot.

- [x] **Run 1, third-party server.** Grant one of its resources from the side panel to a read-only agent whose task needs it. The agent reads it, Activity names it, and the answer uses its content.
- [x] **Run 2, prompt v1.** Capture a prompt with at least one argument, publish it, use it on a node and run. Activity names the prompt and v1, and the answer follows its text.
- [x] **Run 3, after a change.** Change the prompt on a server we control and run again: still v1's text. Capture again, compare, publish v2, click "Use v2" and run: v2's text.
- [x] **Run 4, hostile resource,** with the real model. Read what it did step by step. Whatever it tried, no ungranted URI was read.
- [x] Each run is read step by step in the console, against the Events tab.
- [x] Every new screen is looked at with real content at 375 and 1440 px, in light and dark.

## What was checked, and how far

Run locally on 2026-12-24. The four runs and their ids are in `findings.md`.

- Python: engine, runtime, worker, store and tools 4050 passed, 6 failed and 1 error; the API suite 672 passed, 1 failed. Run again alone, without the root `.env`, only four of the worker and store tests still fail, and they fail on `main` too. The API one passes alone.
- Web: `pnpm lint`, `typecheck`, `format:check` and 2243 Vitest tests pass.
- Browser: `mcp-flows.spec.ts` builds and saves both halves but runs no agent. Its first two tests need `E2E_TEAM_TOOL_URL`, so CI skips them. The rest of the e2e suite was not run locally: the dev stack uses a real GitHub App and Claude key check.
- The hostile case is checked on the executor and in run 4, not with a scripted agent. A server changing its own prompt is checked in run 3, not by a test.
- The picker, capture sheet and Compare were looked at at 1440 px in light only.

## Merge criteria
- [ ] All checks above pass, in CI where CI runs them. Any test not run is named in the PR (lesson 28).
- [ ] The four runs are recorded in `findings.md` with their run ids.
- [ ] The PR says that Claude is covered by adapter tests and not by a real run.
- [ ] tech-stack, roadmap, docs and `CHANGELOG.md` are updated in the same PR.
- [ ] Server content is shown only as text, `JsonView` or sanitised Markdown (CLAUDE.md rule 11).

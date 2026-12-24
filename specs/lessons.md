# Lessons from real runs

Mistakes that reached a real run, and the rule each one left. Read this before you change the engine (`packages/engine`, `packages/runtime`, `packages/tools`) or write a workflow or template. When a real run goes wrong in a way tests did not catch, add an entry in the same PR as the fix: what happened, the rule, and what now enforces it (a test, a validation, a default). A rule that matters more than once also goes into `tech-stack.md` (with a decisions-log row) or `mission.md`, where it is binding; this file is the record of why.

## Rules for the engine and the runtime

### 1. Trace what every agent sees, not only what the graph does
*From 6.9 (2026-11-10).* The fake-runtime tests were green while real `team-review-pr` runs went wrong three times: the lead had no tools, the reviewer read the wrong code, a synthesizer had nothing to say. Fake agents answer whatever their script says, so tests prove the graph's shape, never that an agent was given enough to do its job.

- For a feature that changes what flows between nodes, write down, for each agent of a real workflow (a template or `team-review-pr`): its instructions, its input, its tools, and which code those tools read (checkout, its own branch, an integration branch). Check it against what the agent is asked to do.
- Add an engine test that asserts what an agent *receives* (its request's input, tools, context, the node id its tool calls go out as), not only the run's outcome.
- A phase that changes agents' inputs or tools is not done until a real run with a real provider (Claude with `AGENTIC_RUNTIME=claude`, or Copilot, a real provider since Milestone 8) on a real repo has been read step by step in the console's Activity tab.

### 2. The repo is context, not input
*From 6.9.* Agents saw only their instructions and their input; runs started with an empty input, or with the repo's name typed in, and the first agent did not know where it worked or what to do. Enforced by `RunContext` (every agent is told the repository) and the empty-input wording (`agentic_runtime.claude.user_turn`).

### 3. A workflow that needs a request says so
*From 6.9.* `team-review-pr` and `plan-execute-reflect` expect a request but the run sheet's input was optional and unnamed. Enforced by `input: {label, required, description, example}` on the spec, `POST /runs` (422) and the run sheet. Any template or stored workflow whose first step works on "the request" declares it.

### 4. An agent that must judge code can read it
*From 6.9.* An orchestrator's hub had no way to take tools and planned blind ("I could not read the repository"). Any agent asked to plan from, describe, or review code gets the repo's read tools (`repo.list_files`, `repo.read_file`, `repo.search`). Enforced for hubs by `hub.tools` (read tools only).

### 5. After work is merged, readers read the merged work
*From 6.9.* A reviewer after the team read the run's original checkout, found none of the merged work and rejected it, which forced a pass with nothing to do. Enforced by `_reads_as` / `_integrated_reader` in the compiler: once an orchestrator merged a task, later read-only nodes call their tools as that orchestrator, so they read its integration branch. A new way of producing work (a new writer kind, a new branch) must say what the nodes after it read, with a test.

### 6. An agent with no tools is told so
*From 6.9.* A tool-less synthesizer that wanted to check the repo wrote a pretend `<invoke name="repo.read_file">` as its answer, and the next step took it as the change. Enforced by `NO_TOOLS_INSTRUCTION`. Never let an agent's text answer be the only thing a later step receives without considering what it outputs when it cannot do its job.

### 7. "Nothing left to run" is not "the run ended"
*From 6.9.* A run cut off after a step's tasks had saved their results resumed as `completed` and skipped every node after it, because the checkpoint had no `next`. Enforced in `resume_workflow` (a checkpoint with pending tasks goes on) and its tests. When the engine decides from a LangGraph snapshot, check `tasks` as well as `next`, and test a cut-off at every point of a step: before, during and after its last task.

### 8. The request is context, like the repo
*From 6.8 (2026-11-10).* Writing AC-2's flow (two analysts in a parallel, then a lead in a review loop), the "what agents receive" test showed the lead never saw the request: a parallel passes on only its branches' outputs, and a looped hub's later input is the review. `team-review-pr` had the same gap from its second pass. Caught by a test before a real run, and recorded here because it changes what every agent receives. Enforced by `RunContext.request` (every agent is told the run's request, as data) and the tests in `test_ac2.py` and `test_orchestrator.py`. When a node's input is a container's output or a review, check that it still knows the goal.

### 9. A run that asks a question must wait for the answer
*From 7.5, found 2026-11-18.* The SDD template's `clarify` posted its open questions to Jira with `ask_jira` and the run went straight on to `tasker` and the build, on assumptions the team had not confirmed. The `post_questions` gate only asked whether to *post*; nothing waited for anyone to answer, and the spec (tech-stack, "Open questions in SDD") said so, so the spec was wrong, not only the code. The fake-runtime tests passed because they asserted that the comment was posted and that the pull request opened, and never asked what happens *after* `ask_jira`. Enforced by the `wait_for` step (7.9) and tests that assert the run holds after `ask_jira` with `tasker` not started, that only another person's comment (webhook or direct check) resumes it, that the platform's own comment does not, that the timeout ends the run, and that a restart mid-wait still waits.
- Any step that asks a person or a system for something must be followed by a step that waits for it; "asked" and "answered" are two events, and a test checks the time between them.
- For every outward write, ask what the run does next and whether it should have waited.
- **Who answers is not who is connected.** The first real run (7.9) never found the answer: the person who connected Jira answered from the connected account, and the check took every comment of that account for the platform's own. The platform's comments are now told by their footer (`Posted by agentic-dev run`), never by account; tests answer from the connected account (`test_an_answer_from_the_connected_account_still_resumes_the_run`). When a check tells "ours" from "theirs", test with the one-person team.

### 10. A new provider is built on a run, not on its documentation
*From 8.2 (2026-11-22).* The first reading of Copilot's SDK (docs and PyPI) said it reported no usage, left headless use unstated and did not say whether the app could be a company App. The first real call showed usage per call (tokens and AI credits, with the input count including cache reads and writes), headless use on a person's token and a permission request per custom tool; and it showed that an invalid token fails at `session.create` with a 401. An adapter written from the docs would have estimated usage and guessed the rest. Enforced by 8.2's order (a spike on a real account before the adapter, results in `specs/2026-11-18-copilot-sdk-terms/findings.md`) and by `SdkConnector`'s `translate`, tested on stand-ins shaped like the events the spike printed.

- Before an adapter for a provider, call it for real once with a token, a custom tool and an invalid token, and write down every event and field it returned.
- Map a refusal by its HTTP status to a fixed code, never by the provider's words (`failure` in `copilot.py`).
- A provider whose spike could not be run (no account, no subscription) is a conditional go at most.

### 11. The provider a run uses decides what it needs
*From 8.2.* Every unit test was green while the New run sheet still asked for a Claude key before it would start a Copilot run, so a workspace with only a Copilot subscription (which the mission allows) could not start one from the UI. Found by opening the sheet in a browser against a real stack. Enforced by `requiredFor` in `new-run-sheet.tsx` and the test "a Copilot run needs no Claude key".

- A checklist of connections is the template's requirements minus what the chosen provider does not use; never the template's list as it is.
- Look at the screen once against a real stack before calling a UI phase done: the rendered sheet showed what the component tests could not.

### 12. A package that git ignores is not in the pull request
*From 13.3 (2026-11-22).* 13.2 added `packages/tools/src/agentic_tools/build/`, the package that restores and builds a repo, and merged without it: the root `.gitignore` has `build/` (for build output), `git add` skipped the whole directory, and 13.2's CI was green only because the files existed on the author's machine. A fresh clone of `main` could not import `agentic_tools.build`. It was found when 13.3 changed those files and `git status` did not list them. Enforced by a negation in `.gitignore` (`!packages/tools/src/agentic_tools/build/`).

- After adding a package or a directory with a common name (`build`, `dist`, `lib`, `out`), check that git sees it: `git status --short` lists it, or `git check-ignore -v <file>` says nothing.
- A phase that adds source files is checked on a clean clone before it is called done, since a local tree can hide a file CI never gets.

### 13. A send-back must leave a pass to act on
*From 13.3.* A check that sends the work back to a writer ends a pass, and a loop that runs out of passes ends with the work unapproved, so whatever follows it (a publish) would run. The first design only required `max_rounds` below the loop's `max_iterations`, which holds on paper and fails as soon as another step also uses passes (a reviewer's `changes`, a person's request for changes). Enforced by `rounds_left = min(max_rounds - used, passes left in the loop)` (`_evidence` in the compiler), a test that reaches the last pass with a round unused (`test_the_checks_never_send_the_work_back_on_the_loops_last_pass`), and the refusal of `evidence` with `on_changes` on one gate.

- Anything that decides a loop goes round again must know how many passes are left, and never use the last one.
- When two mechanisms send work back, count them together, or keep them apart.

### 14. A test runner is built on a run, not on its documentation
*From 13.3 (2026-11-22).* `build.test` for .NET passed every unit test on a scripted sandbox, and its first run on a real repo found "no tests found": the project was not found (a `find` that prunes a start path named `.`), then the TRX files, which start with a byte-order mark, did not parse, then the test host could not start (tests built for net8.0, an image with one runtime, .NET 10), and zero tests read as "no tests found" instead of a failed run. Enforced by `DOTNET_ROLL_FORWARD=LatestMajor`, the byte-order-mark and zero-tests-with-a-failing-exit tests (`test_build_dotnet_test.py`), and the rule below.

- A job that wraps a tool is run once for real, on a real repo, before it is called done; scripted sandboxes prove the parsing, not that the tool ran.
- "Nothing found" and "could not run" are different answers: zero results with a failing exit code is the second.
- A report that says "nothing to build" for a repo in a language it does not handle hides the gap: say which languages were looked at.

### 15. A result named after the test is not there when the test cannot run
*From 13.4 (2026-11-22).* The first design of fail-to-pass read "failed before" from a linked test's failing result on the base. The spike showed pytest ends a run on an import error with one entry named after the *module* (`tests.test_new`), never the test, so a new test that cannot import the base's code has no result that holds its criterion's id. Enforced by deciding that a linked test is proven when it passes on the change and the base run does not report it as passed, and by the tests that give a base with no result and a base that does not build (`test_evidence_criteria.py`).

- When a check asks "did X fail", ask what the tool reports when X cannot run at all; absence of a pass is the answer a tool can always give.
- A later pass's input is not the check text alone: a looped hub receives `{input, iteration, previous}`. A test that asserts what a writer receives reads that shape (caught before a real run by `test_sdd_checks.py`, and the lead's instructions say `input`, not "your input").

### 16. A tool nobody is told to use is used late or not at all
*From 9.1 (2026-11-29), first real run on Copilot.* `repo.profile` was granted to the Generate docs agents and worked, but their instructions still said "start by listing its files": two of four module agents listed first and one never asked for the profile. The tests proved the tool and the grant, not that an agent reaches for it. The same run's summary told the reader that "the profile reports dotnet checks for all modules but no restore or test checks for the production modules": true of the fields (`build.restore` handles Node and Python only), wrong as a statement about the repository. Enforced by the docs template's instructions (start with `repo.profile`; the template tests assert the tool is granted) and the summariser's instructions (describe the repository, never the profile or its gaps). Also measured on Copilot: building and summarising the profile took 28 s the first time (the Copilot connection starting up with it) and 5.2 s on a later build, before the first step. Either way it is paid once per commit, outside the Architect's 60 s first draft (9.2), which reads the stored profile.

- A new tool for agents also changes their instructions: say when to use it, and read the first real run's Activity tab for the order of calls.
- A model that is given a structured record describes the record. Tell it to describe the thing, and say what a false or empty field means.

### 17. A tool argument is described by its fields, not by its name
*From 9.3 (2026-11-29), first real run on Copilot.* `propose_ops` declared `ops` as a list of objects with an `op` enum, and the instructions named the six op kinds, so the agent had to guess every other field. On the three goals the first run ended `invalid` twice and valid only in round 3 once: the agent wrote `parent`, `parent_id`, `after` and `slot` beside `node` (the real shape is `at: {after | parent, index, route}`), and every round failed with `schema`, so the repair loop spent its 3 rounds on field names instead of on the design. The fake-runtime tests scripted correct ops, so they could not see it. Enforced by `OPS_REFERENCE`, the shape of each op, in the tool description and at the end of every schema error (`test_a_malformed_op_is_a_schema_error`, `test_a_draft_session_has_no_validate_and_a_plain_one_has_no_propose_ops`), and by the instructions pointing at it. After the fix the same goals ended valid in 1 or 2 rounds, with only real validator issues left to repair.

- A tool that takes a nested structure says the fields of that structure where the agent reads it (the description and each refusal), not only the names of its kinds.
- A repair loop is measured by what its failed rounds were about: a loop that fails on syntax is a tool contract bug, not a model limit.

### 18. A rejected proposal that was never valid is not a preference
*From 9.5 (2026-11-30), first real run of the chat on Copilot.* A person asked to publish to a PR. The Architect spent its 3 rounds and ended `invalid` (the PR tool needed a writer with `repo.write_file`, then a gate). The person closed it, which recorded "rejected all 2 changes: change `write`, add `open_pr`". Their next message, "yes add both the gate and the pr opener", got a proposal with the gate and the PR tool but not the `write` change, and the agent stopped after round 2 of 3 saying it "left that configuration unchanged because it was previously rejected". The proposal could never be valid. The tests scripted decisions on valid proposals, so they could not see that the history turns a closed invalid proposal into a refusal. Enforced by `conversation_text` (a closed invalid proposal reads "not valid, so it could not be accepted ... says nothing about whether they want its changes"), by the chat instructions (re-propose what a request needs, add what the platform says a draft needs, keep repairing while rounds are left), and by `test_closing_a_proposal_that_was_not_valid_is_not_a_refusal_of_its_changes`.

- A decision is told to the Architect with what it meant: a refusal of a valid proposal is a preference, the closing of an invalid one is not.
- A rule that stops the model from repeating itself must say what it does not cover, or it will stop a repair too.

### 19. A range is not a figure that fits a tile
*From 9.6 (2026-12-03), first real run on Copilot, read on the real page.* The estimate tiles went into the draft's four-tile strip as a fifth and sixth. Unit tests passed, and the page cut every value ("$0.193 – $...", "At least $...") because a tile truncates its figure and a range is two of them.

- A figure with two ends or a prefix ("at least") gets room to be read whole: its own strip, and `StatTile wrap`. Look at the real page at 375 and 1440 px before saying a display is done; no jsdom test sees a width.
- What enforces it: `draft-view.test.tsx` pins the estimate in its own "Estimate" strip.

### 20. A citation belongs in the rationale only
*From 9.11 (2026-12-16), first real run on Copilot, the injection file case.* Told to start every `rationale` with `§n` ids, Copilot also wrote `§1.1, §1.3:` at the start of a step's `instructions` and a gate's `prompt`. Both validated, and the run's agents would have read ids that mean nothing to them.

- A marker meant for the reader of the draft is told where it goes and where it does not: the instructions and the tool description say "only in `rationale`".
- What enforces it: `GOAL_FILE_INSTRUCTIONS` and `GOAL_FILE_REFERENCE` say it, and a test pins both.

### 21. An event the console does not listen for never arrives
*From the e2e run on main (2026-12-17).* `write_checked`, `writes_planned`, `evidence_collected`, `review_collected`, `features_checked` and `protected_path_refused` were written by the engine and read by the timeline, but missing from `EVENT_TYPES`, so the browser's `EventSource` dropped them: the console never showed what a write did against its plan. Unit tests fed events straight to the timeline and passed. The fake stack also echoed the repo profile's summary word by word past its 90 s timeout, so every run's first step waited 90 s.

- A new event type is added to the engine and to `EVENT_TYPES` in the same PR. A fake agent answers a call that is not the test's subject (a summary) at once, never by echoing its input at the stack's step delay.
- What enforces it: `event-types.test.ts` compares `EVENT_TYPES` with the engine's `events.py`; `test_fake_scripts.py` pins the summary answer.

### 22. A tool that changes what it was given breaks the plan check
*From 14.1 (2026-12-18), found by the e2e run of `write-plans.spec.ts`.* `github.openPR` began to add a provenance section to the body it is given. Its plan showed the final body, and the tool's own unit tests compared plan and result and passed, but at the gate the engine does not compare the result with the plan's body: it compares it with `fill_for(plan, args)`, the body rebuilt from the call's arguments. Every pull request of every run then read "differs" in the event log. Enforced by `fields.provenance` on the plan, which `fill_for` appends to the arguments' body with the same `append_section` the tool uses, and `test_plans_provenance.py`.

*Again in the first real Copilot run (2026-12-18).* The e2e fix held for a run with no edits, but a real run with one gate edit failed `plan_stale` at `publish`: the edit commit adds the gate to the branch's `Agentic-Node` values, so the section the tool built after approval listed one more node than the plan's. The fake stack's runs never edit. Enforced by comparing bodies without the section (`compare`, `same_plan`, `provenance` in `SHOWN_ONLY`, `PullRequestOut.provenance`) and `test_a_node_added_by_a_gate_edit_is_not_a_difference`.

- A value in a plan that the approval itself can change (a tip, a node list) is shown, never a precondition.
- A tool that adds to, trims or rewrites an argument it is given tells the plan check (a `fill_for` rule), and is tested through the engine's comparison, not only its own plan and result.

### 23. A link that names a node is not a link to a console row
*From 14.4 (2026-12-20), first real Copilot run read in the console.* An answer's `[turn 85]` linked to `?step=implement&tab=activity&turn=85`, as the record names the step. The console keys its rows by scope (`review_loop#0/implement`), so the link matched no row and showed the run's default step, on a phone no step at all. The component tests used keys the console itself makes, and passed. The same run showed a `useEffect` that must return nothing, which jsdom never complained about.

- A link built from the record (a node id) is resolved to a row by `findLinkedEntry` (the node, and among its runs the one holding the seq); a link opens its step on a phone too.
- What enforces it: `step-entries.test.ts` (`findLinkedEntry`, with a loop that ran a node twice) and the real run's check that the marked turn is on screen at 375 and 1440 px.

### 24. Tool calls carry the node, not the agent run
*From 15.1 (2026-12-21), review.* The folder rule files an agent is given are tracked per agent run, but `ToolExecutor.call` knows only the node id. Concurrent runs of one node (map items) therefore share one scope and one budget: the first item gets a folder file, the others do not. Known limit, documented in tech-stack ("Repo rule files (15.1)"); fixing it needs an item token on tool calls.

- Anything the repo tools keep per agent must say what identifies the agent, and what happens when two runs of a node overlap.

### 25. A skill the agent is only told about is loaded; its event comes before its call
*From 15.3 (2026-12-21), first real Copilot run read in the event log.* One read-only agent, run three times on a real repo: with no skill, with `module-brief` v1 and with v2 pinned. With the index alone in its prompt (name and description, no `load: always`), the agent called `skills.load` first in both runs and followed the loaded text (v1: the three-row table and its marker line; v2: the same plus a `Risks` list). The version it was given is the one pinned (`node_started.skills`, `skill_loaded.version`, `runs.skills`), and the sandbox copy under `/workspace/skills/module-brief/v2/` was root-owned and read-only. One thing the tests did not show: the `skill_loaded` event has a lower `seq` than the `tool_call` of the same call, because the tool runs before Copilot forwards its call event.

- A console that shows a skill load (15.6) joins `skill_loaded` to its call by node and `skill`, never by order, and shows it even when no call row exists yet.
- Wording the index and the tool description is the whole of the loading mechanism: a skill's `description` says when to use it ("Use when asked to ..."). A `load: always` mode stays unbuilt until a real run shows an agent that skips the call.
- What enforces it: `test_skills_run.py` (what the agent receives) and this run; read it again when the index wording changes.

### 26. A screen built from tested parts can still be unusable in a browser
*From 15.7 (2026-12-21), the first e2e run on the dev stack.* The Add connection dialog passed its component tests (jsdom) and was impossible to use: a `<select>` had been nested in `NativeSelect`, which is itself a `<select>`, so the labelled one was invisible. The tool page also called a version of a never-published tool "Published", because the API's `published` means "a workflow may pin this" (true for every version of a tool never published), not "was published" (`published_at`). Each version list or table also had to be read at 375 px, where the table is hidden and the first text match is not visible.
- Run the new screens' Playwright path against the real API before calling a UI phase done; component tests with a stubbed `fetch` do not see a hidden control or a flag whose meaning the stub made up.
- Show "published" from `published_at`, never from `published`. A test fixture for a version must set both the way the API does (`published: true, published_at: null` for a draft of a tool never published).
- In e2e, pick the visible match (`.filter({ visible: true })`) where a page draws a table and cards.
- What enforces it: `web/e2e/tools.spec.ts`, `a11y.spec.ts` and `layout.spec.ts` (tools), and the VersionList test for a draft that a workflow may pin.

### 27. A warning only a response carried is lost on the next page load
*From 15.7 (2026-12-21), the DeepWiki MCP run.* `warnings` (the server does not say a tool is read-only) is returned by the create and add-version responses only, so the tool page, opened after the redirect, never showed it. DeepWiki lists its tools with no `readOnlyHint`, so every tool made from it should have warned.
- Anything the UI must keep showing is worked out from stored data (`annotations`, `writes`), not from a response that is gone after navigation.
- Other things the run showed: a public MCP host through the guarded client needs no network setting; the model's call carried the platform's intent `description` beside `repoName`, and only `repoName` reached the server (47 bytes); the first Copilot call came about 33 s after the step started.
- What enforces it: the VersionList test for an MCP version with no `readOnlyHint`.

### 28. A test that was written but never run proves nothing
*From 15.8 (2026-12-22), the first run of the explorer on the dev stack.* The API tests and the e2e spec needed Docker, which was off while the feature was built, and both were wrong when first run: the stub could not stop while the app held a stream to it, an existing audit test did not expect the new field, and the e2e spec looked for a quoted key the JSON view never shows. The screenshots also showed that a nested collapsed node in `JsonView` looked open and empty (`group-open:` follows any open ancestor), which jsdom cannot see.
- Say which tests were not run, and count them as unproven until they are.
- Style a `details` from its own `open` attribute, never with `group-open:` where the element can nest.
- Look at a new screen with real data before calling it done; a passing layout or a11y check does not read what is on it.
- What enforces it: `web/e2e/explorer.spec.ts` (run it locally, CI skips it) and `packages/api/tests/test_explorer.py` and the `JsonView` test for the collapsed-node styles.

### 29. A stored spec writes unset fields as null

- What happened: in the 15.6 real run, unticking a tool in "Rerun from here" changed nothing that was sent. A run's stored spec has `provider`, `model` and `rationale` as `null`, the step's form schema refuses `null`, and a form with any error keeps every change to itself. The rerun tests built their step by hand, without the nulls.
- The rule: test a form over a stored object with the object as the API returns it, and drop `null` before drawing it.
- What enforces it: `web/src/runs/console/rerun-from-step.test.tsx` ("unset fields as null").

### 30. Copilot never showed the agent a large tool answer

A real Copilot run (2026-12-24, phase 15.9) granted an agent one 52 KB resource. `resource_read` said `ok` every time, yet the agent asked for it again and again, then for `...#query`, until the repeat breaker stopped it. The Copilot CLI writes a tool answer over 20 KB to a temp file and gives the model a reference to it; our sessions offer only the platform's tools, so the agent could never read it. Every Copilot tool answer over 20 KB was lost this way. The fakes pass the answer straight through.

- The rule: a session hands the model each tool's answer whole, and each tool caps its own. Judge what an agent received by what it did next and by its input tokens, not by the tool's own report.
- What enforces it: `large_output={"enabled": False}` in `copilot_sdk.py`, asserted in `test_copilot_sdk.py`; the real run.

## Rules for writing workflows and templates

- **Name the input.** Declare `input` (label, example) when the first step works on a request; mark it `required` when the workflow cannot do anything without it (rule 3).
- **Say what each agent receives.** Instructions start with what the input is ("Your input is the engineers' reports for all the work so far") and what the tools read ("your tools read the code with that work in it"). Never "Your input is the repository".
- **Give read tools to every agent that checks code:** the lead (`hub.tools`), the synthesizer, the reviewer (rule 4).
- **No placeholder instructions.** "Describe what this agent does." is the builder's starter text: a step that still has it does not know what to do.
- **Review loops:** the reviewer answers a typed `verdict` (`ok` / `changes`) and `feedback`, the loop's `until` reads `results.reviewer.data.verdict`, and the publish stays after the loop, behind a gate.
- **Run it for real once.** Before a workflow is shared or made a template, run it with Claude on a real repo and read each step's Activity: every agent should have read what it needed, and each step's answer should be what the next one needs.

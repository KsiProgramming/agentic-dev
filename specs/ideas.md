# Ideas

A parking lot for ideas that are not on the roadmap yet. Capture them here quickly, refine them later, and promote them to `roadmap.md` once they are clear enough to become a phase (then plan them with the `plan-feature` skill).

Status: `💡 Raw` just captured · `🔍 Refining` being shaped · `📋 Ready` clear enough to become a phase · `➡️ Promoted (phase X.Y)` moved to the roadmap · `🗑️ Dropped` decided against (keep a one-line reason). `➡️ Promoted in part (phases X.Y)` names the phases that took part of an idea and says what stays here. An idea that needs a change to `mission.md` before it can become a phase keeps its status and gets a **Parked** line that says which principle or scope it goes against.

---

## Template

Copy this block to add an idea. Only the title and the problem are needed to start.

```markdown
### <Short title>

- **Status:** 💡 Raw
- **Added:** YYYY-MM-DD
- **Problem:** what is missing or painful today, and for whom
- **Idea:** the rough solution, if any
- **Open questions:** what needs deciding before it can be a phase
- **Links:** issues, PRs, discussions, related phases
```

---

## Backlog

### Explore an MCP server's tools, resources and prompts

- **Status:** ➡️ Promoted (phases 15.8, 15.9)
- **Added:** 2026-12-21
- **Problem:** Adding an MCP connection (15.4, 15.7) shows only the server's tools, and only inside the "New tool" form. A tech lead cannot see the server's resources (documents) or prompts, try a call before defining a tool, or judge what the server would give an agent. Runs ignore resources and prompts altogether. Testing the public DeepWiki server in 15.7's real run made the gap plain.
- **Idea:** An explorer on the connection's page, like MCP Inspector or FastMCP's dev UI: list tools with their schemas, list and read resources, list prompts and render one with arguments, try a tool, and turn a listed tool into a team tool. Then let flows use resources (granted by URI, read as data) and prompts (published as frozen, reviewed versions, as skills are).
- **Open questions:** How are binary resources and large resources capped and shown? Do resource subscriptions or server notifications matter? Does a prompt with embedded resources pin those too? Is reading a resource an untrusted read even on a team's own server (13.9)?
- **Links:** roadmap 15.3, 15.4, 15.7, 13.9; MCP Inspector

### User-authored tools, published for flows and agents

- **Status:** ➡️ Promoted (phase 15.4)
- **Added:** 2026-10-23
- **Problem:** Agents can only call the platform's own MCP servers (`repo`, `github`, `jira`, …). A team that needs its own tool, such as an internal API, a custom linter or a deploy check, has no way to add it and reuse it.
- **Idea:** A user creates a tool (name, description, input/output JSON Schema, plus an implementation: an HTTP endpoint, a container, or an MCP server they host). They test it, then publish a version to the workspace. Once published it can be used in two places: as a `tool` node in a flow, and in an `agent` node's tool grants so the agent can call it. A tool registry would list tools with their versions, owners and the permissions they declare.
- **Already covered:** 10.1 *Plugin nodes* (a manifest plus a container/HTTP endpoint in its own sandbox) covers a code node in a flow, but not a tool an agent calls. 6.6 sets the draft → published versioning pattern, but only for composites. The mission says users extend the platform with plugin nodes, and tech-stack says tools are granted per node through the node manifest.
- **Open questions:** Does one manifest describe both a plugin node and an agent tool? How are third-party code and its credentials sandboxed, given that agents never see credentials? Is a tool scoped to a workspace or shared across workspaces? Who may publish? Does a write tool need a gate? It has to behave the same on Claude and on Copilot (principle 4).
- **Links:** roadmap 1.6, 5.3, 6.6, 10.1, 10.2

### Skills usable in flows and agents

- **Status:** ➡️ Promoted (phase 15.3)
- **Added:** 2026-10-23
- **Problem:** Know-how such as "how we write ADRs", "our PR conventions" or "how to upgrade a .NET project" gets pasted into node instructions again and again. Nothing reuses it or versions it.
- **Idea:** A skill is a published, versioned package: instructions, plus optional reference files, scripts and the tools it needs. It is attached to an `agent` node, which loads the skill when the task matches, or used as a flow step. Skills live in a workspace registry next to templates and tools. Agent Skills (`SKILL.md`) may be a fitting format.
- **Already covered:** Nothing directly. The closest are 6.6 composites (reusable subgraphs, not reusable know-how) and 9.9 promoting a flow to a template.
- **Open questions:** Is the format portable across Claude and Copilot (AC-6)? Can a skill bring its own tools (see the idea above)? How does it get into the sandbox? Can the Flow Architect find skills, maybe as a `list_skills` tool next to 9.2? Do bundled scripts need the same trust controls as plugins?
- **Links:** roadmap 6.6, 8.3, 9.2, 9.9

### Repo healer: continuous maintenance agent

- **Status:** ➡️ Promoted (phases 18.1, 18.2, 18.4)
- **Added:** 2026-10-23
- **Problem:** Repos drift: dependencies get outdated, security advisories pile up, deprecated APIs and syntax remain, lint debt grows. The audit template (4.6) reports once, but nothing keeps a repo healthy over time.
- **Idea:** A "Heal repo" template, or an agent run on a schedule. It scans for package updates, vulnerabilities (CVEs, secrets) and outdated or deprecated syntax. It groups and ranks the findings, then opens issues for things that need a human decision and fix PRs (behind a gate) for safe fixes, such as a dependency bump with passing tests or an automated syntax migration. It avoids duplicate issues and PRs across runs.
- **Already covered:** 4.4 deterministic tool nodes (linter, dependency scanner, secret scanner), 4.6 the read-only "Audit codebase" template, and 6.7 turning selected audit findings into fix PRs. Missing: scheduled or recurring triggers (today runs start only manually or from a Jira or GitHub webhook), a `github` tool to create issues, package-update detection and fixes, and dedupe against existing issues and PRs or Dependabot.
- **Open questions:** A schedule trigger (cron per repo) as its own phase? Does creating an issue go through a gate (the mission lists push, PR, repo creation and Jira changes)? Should it work alongside Dependabot/Renovate or replace them? How do we keep it from flooding a repo with PRs (batching, budget, max open PRs)?
- **Links:** roadmap 4.4, 4.6, 6.7, 7.3, 7.6

### Upload a Markdown file instead of writing definitions by hand

- **Status:** ➡️ Promoted (phases 7.7, 9.11, 15.5)
- **Added:** 2026-10-23
- **Problem:** Every definition is filled in by hand: a run's input or description, a workflow spec, and the manifests of tools, skills and plugin nodes (names, descriptions, JSON Schemas, parameters). Teams usually already have this written down in Markdown (a feature spec, a README, an ADR, a `SKILL.md`) and have to type it all again.
- **Idea:** Anywhere a description or definition is asked for, the user can upload or paste a `.md` file:
  - **Run input:** the file becomes the description or spec the agents receive, for example the spec an SDD run implements, without going through Jira.
  - **Workflow:** the Flow Architect reads the file as the goal and drafts the graph, so the user reviews a draft instead of building it from scratch.
  - **Tool / skill / plugin definitions:** an agent extracts a draft manifest (name, description, inputs/outputs schema, parameters) from the file. The user reviews and edits it in the form before publishing. A `SKILL.md` can be imported almost as it is.
  The extracted definition is always shown as an editable draft that passes validation. Nothing is published straight from the file.
- **Already covered:** In part. 9.4 turns a plain-language goal into a draft (typed text, not a file). 7.4–7.5 feed Jira fields to the spec writer. 5.4 generates the side-panel forms from JSON Schema. There is no file upload, and no extraction of a manifest from Markdown.
- **Open questions:** Where does the uploaded file live: a run artifact (4.3), a stored version, or both? The content is untrusted data, never instructions (principle 5), so how is it shown and quoted to agents? What are the size limits, and can a file reference images or other files? Should a file from the repo also be accepted (e.g. `docs/spec.md`), not only an upload?
- **Links:** roadmap 4.3, 5.4, 7.4, 7.5, 9.4; the tool and skill ideas above

### Workflows that work on several repos

- **Status:** ➡️ Promoted (phases 19.1, 19.2, 19.5–19.9); reshaped 2026-11-15, see "Challenge" below
- **Added:** 2026-11-02
- **Problem:** A run works on exactly one repo: `POST /runs` takes `repo` or `new_repo`, the sandbox clones that one checkout, and every `repo.*`, `scan.*` and `github.*` call acts on it. A team cannot draw "agent A studies the API repo, agent B studies the web repo, a third agent combines their findings", which is common for cross-service changes, audits and migrations. A feature that spans three microservices needs research on each, an agreed change to the contracts between them, an implementation in each, checks that the services still work together, and pull requests that are merged in the right order.
- **Idea (first version):** A run takes named repos (`repos: {api: …, web: …}`) and a node picks one (`repo: "api"`); a node with none uses the first. The sandbox clones each into its own folder; the repo tools act on the node's repo; each writer's branch and pull request target its own repo, and each still passes a gate. The fan-in already exists: a `parallel` of agents, then a `reduce` (`agent`, `dedupe` or `vote`). The run sheet asks for each repo, the side panel gets a repo picker per node, and the console shows which repo a step worked on.
- **Challenge (2026-11-15):** The first version answers "can a node pick a repo". It does not answer how to ship a change across services safely. Five gaps:
  1. **Drawing one node per repo does not compose.** "Three researchers, three implementers, three reviewers" drawn by hand is nine nodes, and a fourth service means editing the graph. The work per repo is the same flow, so it should be written once and fanned out over the repos.
  2. **Parallel implementers with no agreed contract drift apart.** If the provider and the consumer are changed at the same time, each guesses the other's API. The contract change (OpenAPI, protobuf, GraphQL, events) has to be designed and approved first, then frozen for the implementers.
  3. **Separate PRs hide the change.** Two PRs approved at two separate gates lose the picture of the whole change, and nothing says which one to merge first.
  4. **Compatibility during rollout is not checked.** For a while, the old consumer runs with the new provider (or the reverse). Nothing checks that, and nothing runs consumer-driven contract tests.
  5. **"Repo" is too narrow.** A service can be a folder in a monorepo. A model built on whole GitHub repos does not fit a monorepo and does not leave room for other forges later (a v1 non-goal, to come later as MCP servers).
- **Design (reshaped):** each part is a small piece that works with the existing primitives, so nothing is a fixed multi-repo menu (mission: open orchestration).
  - **Repo roles, not repos.** A workflow declares the roles it needs as typed parameters: `repos: {api: {description, access: read | write}}`. A role binds to a **repo, a path inside it and a ref**, so a monorepo with two services and two repos with one service each look the same to the flow. The run binds each role; a node names its role (`repo: "api"`), and a node with none takes the workflow's first. A node may add other roles **read-only** (`reads: ["api"]`), for example a consumer's implementer that reads the provider's contract.
  - **Systems.** A workspace stores a *system*: its roles bound to real repos and paths, and the edges between them (`web consumes api through openapi.yaml`, `billing subscribes to orders.v1 events`). A run can bind a whole system at once. The edges give the merge order, tell the contract checks what to compare, and give the Architect what it needs. A system is versioned like a workflow (principle 1). It lives in the workspace and is edited in the console; a team that keeps it in code may instead point it at a system manifest file in a repo, which the console imports and keeps in sync, each sync a new version (decided 2026-11-15).
  - **Fan-out over roles.** `map` takes `over: repos` (the run's roles, or the ones a node lists): each item's body is bound to its role, so "study each service" is one node. `subflow` and composites take a role binding (`repos: {target: "api"}`), so a composite written for one repo (research, implement, review) is reused for every repo with no change. An orchestrator may plan tasks across roles: each task names one of the roles the orchestrator allows, and each role gets its own integration branch (6.3).
  - **Contract first.** A deterministic `contract.diff` tool compares a contract at the base and at the change (OpenAPI, protobuf through `buf breaking`, GraphQL, AsyncAPI) and returns breaking and non-breaking changes in the findings format (4.4), so it can sit in the evidence pack (13.3). The approved contract change becomes a protected path (13.5) for the implementers: they read it but cannot change it. Contract first is the template's default, not a rule (decided 2026-11-15): a custom flow may skip it, but a change set that changes a contract on a system edge without an approved contract step is flagged at the gate.
  - **Change sets.** A run's PRs across repos form one *change set*, with an id, the merge order taken from the system's edges, and links to each other in every PR body and in the commit trailers (14.1, `Agentic-Change-Set`). One gate shows every repo's diff and evidence side by side. Each repo is approved on its own (decided 2026-11-15): a rejected repo's PR is not opened, and a dependent repo can still be approved, with a warning at the gate and in its PR body that it depends on a change that was not opened. Teams decide, the platform shows the risk. If opening a PR fails, the set is "partial" and can be retried, never left silently half-open.
  - **Merge order, not deployment.** The platform never merges (principle 3) and never deploys (cloud writes and deploys stay out). It posts an `agentic/change-set` check run on each PR that stays pending until the PRs before it in the merge order are merged (read from PR webhooks, as in 18.5). A team that marks the check as required in branch protection gets the order enforced by GitHub. A provider change that breaks a consumer has to be expand/contract (add the new field, migrate the consumers, remove the old one later), and the gate shows which step this change set is.
  - **Cross-service tests.** Consumer-driven contract tests (Pact first) run in job containers inside the same run: the consumer's pact comes from its changed code and is checked against the provider's changed code, and the old consumer's pact against the new provider for the rollout window. A team's own Pact Broker, `can-i-deploy` or another checker plugs in as a user tool (15.4) or a plugin node (10.1) that returns the findings format. Nothing is hard-coded to one tool. The platform stops at contract tests (decided 2026-11-15): running the changed services together end to end stays the job of the team's CI or preview environments, which a run can read through the CI tools (18.5).
- **Answers to the first version's open questions (proposed; the 19.x plans decide):**
  - **Declared roles or free names?** Declared, as typed parameters of the workflow, like a template's parameters (15.2). Validation checks a node's `repo`, `reads` and fan-outs against them; the run sheet asks for each; free names cannot be validated.
  - **One sandbox or one per repo?** One sandbox per role, under the run's single policy, budget and event log. Reasons: least privilege (an agent reaches only its role's checkout; another role is mounted read-only only when the node's `reads` names it); each service builds with its own stack and job containers (4.8); and a role's failure or cleanup does not touch the others. The cost is more containers per run, capped by a new `max_repos` policy limit.
  - **GitHub App access?** Every role's repo must be reachable from an installation the workspace connected. `POST /runs` checks each one and refuses a run naming the role (`repo_unreachable`, `installation_gone`). Roles may come from different installations (different organisations). Each tool server gets an installation token **scoped to that one repository** and only the permissions its tools need, never one token for all the repos.
  - **How the Architect (9.x) chooses repos?** It does not choose them. People choose repos by binding a system or roles. The Architect reads the system (roles, edges, each repo's 9.1 profile at its SHA), declares the roles its draft needs, and says in each node's reason why it works on that role.
  - **Same on Copilot (AC-6)?** Yes, by construction: roles are enforced in the platform's tool servers (principle 4), not in prompts, so a provider sees only the tools for its node's role. 8.3's AC-6 suite gets a two-repo case.
- **Safety:** reading a private repo and writing a PR to a public one is an outward leg for the lethal trifecta check (13.9): writing to a repo less private than one the flow reads is flagged. Governance (20.3) lists the repos a workspace may bind. Repo content stays data (principle 5), including content one role reads from another.
- **Decided (2026-11-15):** partial change sets are allowed with a warning; a system lives in the workspace, optionally synced from a manifest file in a repo; the platform stops at contract tests, and end-to-end runs of several services stay with the team's CI or preview environments; contract first is the template's default, and a contract change no step approved is flagged at the gate. The system manifest is our own small file (`agentic-system.yaml`: `version`, `name`, `roles` with repo, path and ref, `edges` with the contract's role, path and kind), checked against a JSON Schema, plus an importer for Backstage catalog entries (`Component`, `API`, `System`, `providesApis` / `consumesApis`; path and ref from annotations). Merging in order is the ordered `agentic/change-set` check only: people merge; stacked PRs re-based by the platform, a merge train run by the platform (which would need a change to principle 3) and GitHub's merge queue are not planned.
- **Still open:** Nothing blocks 19.x. Revisit stacked PRs once 18.6's PR shepherd exists, if long chains of PRs prove slow to merge.
- **Already covered:** Nothing. 6.5 `subflow` calls another workflow, but on the parent's repo. 4.5 merges findings from several sources within one repo.
- **Links:** roadmap 4.4, 4.5, 6.3, 6.5, 6.6, 9.x, 13.3, 13.5, 13.9, 14.1, 15.4, 18.5, 20.3; ideas "Template library" (Contract tests between services); seen while testing 5.8 on GildedRoseKata

### Publish a stored workflow as a template

- **Status:** ➡️ Promoted (phase 15.2)
- **Added:** 2026-11-02
- **Problem:** Saving a workflow in the builder makes a new version (5.1), listed under Workflows (5.8), but never a template: templates are Python code (`agentic_engine.templates`) served read-only by `GET /templates`. A tech lead who builds a good flow cannot offer it on the start screen to the rest of the team, although the mission names "publishing templates" as the tech lead's entry point.
- **Idea:** "Publish as template" on a stored version: a name, description, icon, the connections it requires (worked out from the spec, as `workflowRequires` does), and which parameters a user fills in when starting it (for example an agent's instructions or a list of paths). The template is stored per workspace, versioned (draft → published, as 6.6 does for composites), and shown in the gallery beside the built-in ones; updating it publishes a new version.
- **Already covered:** In part. 9.9 promotes highly rated flows to templates automatically (the Architect's learning loop), not on a user's request. 6.6 sets the draft → published pattern for composites. 5.2 opens a template in the builder, the other direction.
- **Open questions:** How are a template's parameters bound to the spec (JSON paths, as `setParam` uses)? Workspace-only, or shared across workspaces? Who may publish? Do built-in templates move to the same storage? Answered in 15.2: parameters bind by path as `setParam` does (several targets of one kind allowed, an allow list of bindable paths); templates are per workspace; with no users yet the workspace is the actor, so anyone in it may publish; built-in templates stay Python code.
- **Links:** roadmap 5.1, 5.2, 5.8, 6.6, 9.9; mission "Who we serve"

### Later agents can read what earlier writers changed

- **Status:** ➡️ Promoted (phase 13.1)
- **Added:** 2026-11-02
- **Problem:** Each writer commits in its own worktree and branch (`agent/<run>/<node>`); a later agent has only the base checkout. A reviewer agent placed after a test writer and a refactoring writer cannot read either branch, and their replies are not kept unless the spec gives them `writes`. Only the gate's review sheet shows the diffs, to the human. Testing 5.8, a review agent guessed artifact names and reviewed nothing.
- **Idea:** Give agents read access to the run's writer branches: `repo.diff {node}` (the files a writer changed and the diff against its base) and `repo.read_file {path, node}` to read a file as a writer left it. Optionally, a writer's final reply is kept as an artifact by default (`<node>-report.md`). The node's input says which writers ran before it.
- **Already covered:** In part. 6.3 merges worker branches into an integration branch before the final PR, which a later agent could then read. 3.6 and the gate review sheet show the diffs to the approver. 4.3 artifacts carry what a spec declares with `writes`.
- **Open questions:** Is this enough once 6.3 exists, or still needed between writers in sequence? Read-only for every later agent, or only for ones granted it? How large may a diff be before it is cut (the 256 KB artifact cap)?
- **Links:** roadmap 3.6, 4.3, 6.3, 6.4

### Recover runs lost between the queue and the worker

- **Status:** ➡️ Promoted (phase 12.1)
- **Added:** 2026-11-02
- **Problem:** A worker pops a run id from Redis, then claims the run in Postgres. If it crashes between the two, or while parsing the stored spec (seen on 2026-11-02: a worker older than 5.4 could not parse `budget_usd`), the id is gone from the queue and the run has no lease, so `reclaim_expired_run` never sees it. The run stays "Queued" for good, and the console shows "Waiting for the run to start…" with nothing to explain why.
- **Idea:** Treat Postgres as the queue's source of truth: on startup and on a timer, the worker re-enqueues runs that have been `queued` with no lease for longer than a threshold. A run that fails to load (a spec this worker cannot parse) is failed with a clear `failure_reason` rather than crashing the worker. The console could show "Queued for N min" and a hint once that passes the threshold.
- **Already covered:** In part. Leases and `reclaim_expired_run` (1.3) resume only runs a worker stopped mid-way, not runs it never claimed. Rerun (2.6) lets a user start over by hand.
- **Open questions:** Is a version check between API and worker (refusing to claim a spec from a newer schema) needed as well? Still open: 12.1 fails such a run with a clear reason, and the deployment guide rolls workers out before the API. Answered by 12.1: the threshold is 60 s since the run was queued or last announced (an id announced twice is harmless, since one claim wins), and every worker sweeps, as for gate expiry.
- **Links:** `agentic_worker.main._next_run`, `agentic_store.lease`, `agentic_store.queue.requeue_stale_runs`; principle 9 (nothing is lost)

### Keep agents' code when a run fails or its worker crashes

- **Status:** ➡️ Promoted (phases 12.2, 12.3)
- **Added:** 2026-11-10
- **Problem:** A run's history is safe in Postgres (events, approvals, run artifacts, checkpoints after each node), but the code its agents write lives only in the run's sandbox volume: the clone and the writers' commits on `agent/<run>/<node>` and the integration branch, until the gated `github.openPR` pushes them. Today that code is lost in several cases:
  - **The run fails, is cancelled, or its approval expires:** the worker deletes the sandbox when the attempt ends (`_attempt` in `agentic_worker.main`); only a run paused at a gate keeps it (`sandboxes.keep`). The user sees what the agents did in the console but cannot get the code back, and a rerun starts from scratch.
  - **The worker crashes mid-run (to confirm with a test):** the checkpointer (1.3) skips the steps that completed, but the sandbox is reopened with `reuse` only after a gate decision (`reuse=decision is not None`), so the resumed run seems to start from a fresh clone, without the commits of the steps it skips. AC-8 holds for the graph, not for the code.
  - **The sandbox is deleted from outside:** a second stack's worker on the same Docker host (`sweep_orphans` keeps only its own database's runs), `test_docker_sandbox.py`, `docker compose down -v` or a volume prune. Seen on 2026-10-22, when a run waiting at a gate lost its sandbox.
- **Idea:** cheapest first, 1 and 2 together as one phase:
  1. **Keep a failed or cancelled run's sandbox** for a time to live (like the 72 h approval expiry), swept after; the console says until when, so it can be inspected or reused by a rerun.
  2. **Save each writer's commits outside the container** when its step completes: a `git bundle` of its branch in Postgres (or object storage in production), restored into the sandbox when an attempt resumes, a run is rerun, or a sandbox is found missing. This closes the crash gap and the sweep gap.
  3. **Push agent branches to GitHub as they are committed** (the most robust): pushing is irreversible (principle 3), so only behind a gate or a workspace opt-in, to a namespace no one reviews (`agentic/wip/<run>/…`), never a PR.
- **Already covered:** In part. 1.3 resumes the graph after the last completed node; 4.3 keeps run artifacts in Postgres and copies them into a fresh sandbox; 2.6 reruns a whole run from scratch. "Rerun from a node, with the code as it was there" below needs the same saved commits.
- **Open questions:** First, a test that kills a worker after a writer's commit and checks what the resumed run's branch holds. How big may a bundle get, and is it kept per node or only the latest per branch? How long are failed sandboxes and bundles kept, and does a budget or a disk limit cap them? Can a rerun start from a failed run's code, or only from the repo's head (a new run, same history)? In production (10.2), where do bundles live?
- **Links:** `agentic_worker.main._attempt`, `agentic_sandbox.docker_backend.sweep_orphans`; roadmap 1.1, 1.3, 1.6, 2.6, 4.3, 6.3, 10.2; AC-8; principle 9 (nothing is lost)

### Commit trailers that link a change back to its run

- **Status:** ➡️ Promoted (phase 14.1)
- **Added:** 2026-11-09
- **Problem:** A commit the platform pushes says nothing about where it came from. Once a PR is merged, the link from the code to the run that wrote it (workflow, version, node, approver, cost) lives only in our database. Someone reading `git log` or `git blame`, or a team that stops running the platform, loses it.
- **Idea:** Every commit the platform makes (a writer's commit, an approver's edits, the integration branch) carries git trailers: `Agentic-Run: <run_id>`, `Agentic-Workflow: <id>@v<version>`, `Agentic-Node: <node>` and, for edits made at a gate, `Agentic-Approved-By: <user>`. `git log --format='%(trailers)'` then gives the run of any line of code, and the console links back from a run id. Entire's Checkpoints CLI does the same with an `Entire-Checkpoint: <id>` trailer.
- **Already covered:** Nothing. Commits are made in the sandbox (`agentic_sandbox.review.commit_files`, the repo write tools) with plain messages; the PR body (1.8) links the run, but only on GitHub and only for the PR as a whole.
- **Open questions:** Which ids are safe to publish in a public repo (a run id is harmless; an approver's name or email may not be)? Should the PR body list the same trailers? Do squash merges on GitHub keep them (they keep the PR body, not each commit's trailers)?
- **Links:** roadmap 1.6, 1.8, 6.3; mission "Traceable delivery"; [Entire Checkpoints](https://docs.entire.io/guides/checkpoints/overview)

### Show why each change was made beside the diff at the gate

- **Status:** ➡️ Promoted (phase 14.2)
- **Added:** 2026-11-09
- **Problem:** The gate's review sheet shows the diff, but not why the agent wrote it. To check a hunk, the approver has to leave the review, find the right agent turn in the console and match it to the file by hand. Review is the slow, risky step once agents write the code.
- **Idea:** Each diff hunk in the review links to the agent turn and tool call (`repo.write_file`, …) that last wrote it, with the agent's short note or reasoning for that turn shown inline or on hover. The events log already has every tool call with its node, turn and arguments; the work blocks (11.8) already render turns. Entire builds its product on this point: agent sessions reviewed as artifacts beside the code.
- **Already covered:** In part. 3.6 and the editable gate artifacts show and edit the diff; 11.8 shows agent turns as work blocks in the console. Nothing joins the two.
- **Open questions:** How is a hunk matched to a write when several turns touch the same file (last write wins, or every turn listed)? How much reasoning is shown, given that not every provider streams it? Is the reasoning untrusted text to render as such (principle 5 and rule 11)? Same view on Copilot (AC-6)?
- **Links:** roadmap 1.7, 3.6, 11.5, 11.8; principle 6 (transparency)

### Rerun from a node, with the code as it was there

- **Status:** ➡️ Promoted (phase 12.4)
- **Added:** 2026-11-09
- **Problem:** Rerun (2.6) starts a run over from the first node. When a long flow (an SDD run, an audit with fixes) goes wrong at its last step, the user pays again for every step before it. The checkpointer (1.3) resumes a run that stopped, but nothing lets a user go back to a node and try it again, for example with changed instructions.
- **Idea:** After each node, the run keeps a snapshot of the state and of the code (the writer branches' commits are enough while writes go through git). The console offers "Rerun from here" on a node: a new run starts from that node's checkpoint, with the code restored, optionally with edited node parameters, and links to the run it came from. Entire's `rewind` restores code to an earlier checkpoint of an agent session in the same way.
- **Already covered:** In part. 1.3 durable execution keeps a checkpoint after each node; 2.6 reruns a whole run; 5.7 runs any version of a workflow. 7.6 (a review comment resumes the run) and 9.8 (runtime adaptation at checkpoints) need the same mechanism.
- **Open questions:** A new run or a new attempt within the same run (history and cost reporting differ)? Which edits are allowed from a checkpoint: parameters only, or the graph after the node (a new workflow version)? How long are checkpoints and branches kept? What about effects outside the sandbox that already happened (a pushed branch, a Jira comment)?
- **Links:** roadmap 1.3, 2.6, 5.7, 7.6, 9.8; principle 9 (nothing is lost)

### Keep a run's record in the repo itself (opt-in)

- **Status:** ➡️ Promoted (phase 14.5)
- **Added:** 2026-11-09
- **Problem:** The audit trail of a run (workflow version, prompts, tool calls, cost, approvals) lives only in the platform's Postgres. A team that moves deployments, loses its database or stops using the platform loses the story behind its code, and auditors must be given access to the platform to see it.
- **Idea:** As an opt-in per workspace or workflow, the platform writes a short run record (JSON plus a readable summary) to an orphan branch of the repo, such as `agentic/runs/v1`, which shares no history with the code and holds only metadata. Commit trailers (idea above) point into it. Entire stores its checkpoints the same way, on an `entire/checkpoints/v1` orphan branch, so code branches stay clean.
- **Already covered:** Nothing. The events log (0.5) and audit log view (3.7) keep everything, but only in the platform.
- **Open questions:** Writing to the repo is a write action: does it go through a gate, or is approving the PR enough? What is left out (secrets never; prompts and repo content may be sensitive in a public repo)? Size limits for long runs? Does it conflict with branch protection rules?
- **Links:** roadmap 0.5, 3.7, 10.5; principles 3 and 6; mission v1 decision "open source, self-hosted first"; the commit trailers idea above

### Measure how much of a change people edited before approving

- **Status:** ➡️ Promoted (phase 14.3)
- **Added:** 2026-11-09
- **Problem:** Approvers can edit a writer's diff at the gate, but nobody can see how often or how much. That number is the plainest signal of agent quality per workflow, node and provider, and 9.10 needs an "edit distance" metric for the Flow Architect.
- **Idea:** When a gate is approved, record for each file the lines the agent wrote, the lines a person changed, and the lines kept as written. Show a share per run (a `StatTile` and `Percent` in the console) and per workflow over time. Entire attributes lines to agents or people per checkpoint for the same purpose.
- **Already covered:** In part. Editable gate artifacts (3.6) commit the approver's edits on the writer's branch, so the data exists in git; nothing counts it.
- **Open questions:** Lines or characters? Do edits after the PR is opened (on GitHub) count? Is the number shown to every user, or only in workspace metrics?
- **Links:** roadmap 3.6, 9.9, 9.10; mission "How we measure success"

### Read Entire checkpoints when profiling a repo

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Many teams will commit code written with other agents (Claude Code, Copilot, Cursor). When those teams use Entire's open-source Checkpoints, their repo already holds why that code was written, but our agents never see it.
- **Idea:** The RepoProfile builder (9.1) notices `Entire-Checkpoint` trailers and the checkpoint metadata branch, and offers a read-only tool (`repo.history_context {path}`) that returns the recorded intent behind the code an agent is about to change. The content is data, never instructions (principle 5).
- **Already covered:** Nothing.
- **Open questions:** Is Entire's metadata format stable and documented enough to depend on (it has already moved from one branch to one ref per checkpoint)? Worth it before many repos use it? Same tool for our own run records (idea above)?
- **Links:** roadmap 9.1, 9.2; [Entire Checkpoints](https://docs.entire.io/guides/checkpoints/overview)

### Template library: overview and what it needs

- **Status:** ➡️ Promoted (Milestone 16)
- **Added:** 2026-11-09
- **Problem:** The template library entries below list about 150 templates. Built one by one with no order, they would sprawl, and many depend on capabilities the platform does not have yet.
- **Idea:** Build them in waves, by what they need:
  1. **Repo only, with today's primitives (🟢):** most of the list. Start with Fix an issue, Dependency upgrade, Security audit, Add a CI pipeline and Generate IaC for an existing app.
  2. **Sandbox tooling:** IaC tools (`terraform`, `tflint`, `kubeconform`), a headless browser, a throwaway database, Trivy. Each is an image size and egress question like .NET in 4.8.
  3. **Integrations (🟡):** CI logs and history, the GitHub security API, Jira (milestone 7), read-only cloud access (entry below), read-only database access, vaults.
  4. **Platform features:** scheduled triggers (see "Repo healer"), several repos per run, Markdown upload, templates stored as published workflows.
  Each template is a flow of existing primitives, so the work for most is the prompts, tool grants, checks and a validation run, not engine code.
- **Already covered:** Three templates (Generate docs, Audit, New repo); 7.5 SDD planned.
- **Open questions:** A milestone "Template library" with one phase per wave? A quality bar each template must pass before it ships (a real repo, a cost ceiling, a success rate)? Do templates stay Python code or become stored workflows?
- **Links:** ideas "Publish a stored workflow as a template", "Repo healer", "Workflows that work on several repos", "Upload a Markdown file", "Read-only cloud access per workspace"

### Template library: software engineering

- **Status:** ➡️ Promoted in part (phases 16.1, 16.2); the rest of the catalogue stays here
- **Added:** 2026-11-09
- **Problem:** The start screen offers three templates (Generate docs, Audit, New repo), plus SDD planned in 7.5. The everyday tasks a developer would hand to agents have no ready-made flow, so every team draws them from scratch in the builder.
- **Idea:** Built-in templates, each a flow made of existing primitives. 🟢 = needs only the repo (sandbox and a PR behind a gate); 🟡 = needs a new integration.
  - 🟢 **Fix an issue:** read an issue, reproduce it, fix it, add a test, open a PR (agent → test loop → gate → PR). A first step toward 7.5.
  - 🟢 **Write missing tests:** find untested code and write tests until coverage reaches a target (orchestrator per module → loop on the test run).
  - 🟢 **Dependency upgrade:** move to a new library or framework version (.NET 8 → 10, React 18 → 19) and fix what breaks (plan → gate → implement → build and test loop → PR).
  - 🟢 **Refactor or migration across the codebase:** rename an API, replace a library, move to async (orchestrator, one worker per folder).
  - 🟢 **PR review:** review a PR for bugs, style and spec compliance and post comments (parallel reviewers → merged findings).
  - 🟢 **Dead code and lint cleanup:** remove unused code and fix analyzer warnings (`scan.lint`, 4.8 → agent → PR).
  - 🟢 **API docs and OpenAPI sync:** keep an OpenAPI spec or SDK in step with the code (agent → diff at a gate → PR).
  - 🟢 **Changelog and release notes:** write release notes from the PRs merged since the last tag (agent → gate).
  - 🟡 **Fix a failing CI build:** read the failing job's log, fix the cause, push to the same branch. Needs CI log access.
  - 🟢 **Implement a feature from a spec file:** a Markdown spec in the repo or uploaded → plan → gate → orchestrator → PR. 7.5 without Jira; see "Upload a Markdown file".
  - 🟢 **Reproduce a bug:** write a failing test that reproduces an issue, without fixing it, so a person or a later run can fix it.
  - 🟢 **Language or runtime migration:** JavaScript → TypeScript, Python 2 → 3, .NET Framework → .NET, Java 8 → 21 (orchestrator per folder → build loop → PR).
  - 🟢 **Framework migration:** AngularJS → React, class components → hooks, Next.js Pages Router → App Router, Express → Fastify.
  - 🟢 **Add types:** TypeScript `strict`, Python type hints, C# nullable reference types, until the type checker passes (loop on the checker).
  - 🟢 **Test framework port:** Jest → Vitest, NUnit → xUnit, unittest → pytest, with the same tests passing.
  - 🟢 **Improve weak tests:** run mutation testing (Stryker, mutmut) and strengthen the tests that let mutants survive.
  - 🟢 **Error handling review:** swallowed exceptions, missing retries, unclear error messages, unchecked results (audit → fix PR).
  - 🟢 **Logging cleanup:** consistent levels and structure, no personal data or secrets in logs.
  - 🟢 **Feature flag cleanup:** remove flags that are fully rolled out, and the dead branch of each.
  - 🟢 **TODO and FIXME triage:** fix the small ones, list the rest as proposed issues.
  - 🟢 **Remove duplication:** find copy-pasted code and extract it into shared functions.
  - 🟢 **Scaffold an endpoint or CRUD feature:** following the repo's own conventions (route, handler, validation, tests, docs).
  - 🟢 **Generate a client SDK:** from an OpenAPI spec, with tests and a README.
  - 🟢 **Resolve merge conflicts:** rebase a stale branch on main and resolve the conflicts, with the tests passing (gate before push).
  - 🟢 **Split a large PR:** turn one large change into a stack of smaller, reviewable PRs.
  - 🟡 **Backport a fix:** cherry-pick a merged fix onto release branches and adapt it where it does not apply. Needs release-branch conventions.
  - 🟡 **Contract tests between services:** consumer and provider tests (Pact) across two repos. Needs "Workflows that work on several repos"; promoted as 19.8.
- **Already covered:** In part. 4.6 Audit and 6.7 (audit findings to fix PRs) cover cleanup; 7.5 SDD covers spec-to-PR; 7.6 covers PR comments. The "Repo healer" idea above overlaps with dependency upgrades.
- **Open questions:** Which come first? Suggested: Fix an issue, Dependency upgrade. Is a template Python code (today) or a stored, published workflow (the "Publish a stored workflow as a template" idea above)? Does PR review post comments without a gate (a write to GitHub)?
- **Links:** roadmap 4.6, 4.8, 6.1, 6.7, 7.5, 7.6; ideas "Repo healer", "Publish a stored workflow as a template"

### Template library: DevOps

- **Status:** ➡️ Promoted in part (phase 16.5); the rest of the catalogue stays here
- **Added:** 2026-11-09
- **Problem:** Build, packaging and delivery setup is repetitive and well understood, yet no template covers it.
- **Idea:** 🟢 = repo only; 🟡 = needs a new integration.
  - 🟢 **Add a CI pipeline:** write a GitHub Actions workflow (build, test, lint) for the repo's stack (profile → agent → PR).
  - 🟢 **Containerise an app:** write a Dockerfile, `.dockerignore` and compose file, and check the image builds (agent → build loop → PR).
  - 🟢 **Pipeline hardening:** pin actions to SHAs, add caching, least-privilege `permissions:` and concurrency groups (audit → fix → PR).
  - 🟢 **Observability setup:** add structured logging, health checks and OpenTelemetry to a service (agent → PR).
  - 🟡 **Flaky test hunter:** find tests that fail now and then across CI runs, then fix or quarantine them. Needs CI history.
  - 🟡 **Incident postmortem draft:** a timeline and postmortem from logs, alerts and commits. Needs log and alert sources.
  - 🟢 **Release automation:** release-please or semantic-release, version bumps, tags and a release workflow.
  - 🟢 **Dependency bot setup:** Dependabot or Renovate config with sensible grouping and schedules.
  - 🟢 **Developer tooling:** formatter, pre-commit hooks and `.editorconfig` for the repo's stack.
  - 🟢 **Dev container:** a `devcontainer.json` (Codespaces) that builds and runs the tests.
  - 🟢 **"Run it locally" check:** follow the README in the sandbox, step by step, and fix the steps that fail.
  - 🟢 **CI speed-up:** caching, parallel jobs, test splitting, skipping unchanged paths (static review → PR).
  - 🟢 **CI migration:** Azure Pipelines, Jenkins or GitLab CI → GitHub Actions, with the same jobs.
  - 🟢 **Deployment pipeline:** environments, required approvals and a blue-green or canary rollout in the workflow.
  - 🟢 **Monitoring as code:** alert rules, SLOs and dashboards (Prometheus, Grafana, Azure Monitor) for a service.
  - 🟢 **Runbooks:** a runbook per service from its code, config and alerts (how to restart, scale, roll back).
  - 🟢 **CODEOWNERS:** a CODEOWNERS file from the commit history and folder structure.
  - 🟡 **Deployment failure triage:** read the failed deploy's logs, name the cause, propose a fix or a rollback.
  - 🟡 **Alert triage:** link a firing alert to recent commits and deploys, and propose the likely cause.
  - 🟡 **Branch protection setup:** required checks, reviews and merge rules. Needs GitHub admin rights (a write behind a gate).
- **Already covered:** Nothing.
- **Open questions:** Can the sandbox build container images (Docker in the sandbox is a new trust question), or is a Dockerfile lint enough? Which CI systems besides GitHub Actions?
- **Links:** roadmap 9.1 (RepoProfile); mission non-goals (other hosts later as adapters)

### Template library: cloud

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Cloud reviews (cost, architecture, migration) are slow expert work, and teams already keep much of what they need in their IaC.
- **Idea:** 🟢 = repo only (reads the IaC); 🟡 = needs live cloud access (see "Read-only cloud access per workspace" below).
  - 🟢 **Cloud cost review (IaC):** flag oversized SKUs, missing autoscale and always-on dev resources in Terraform or Bicep (parallel per module → report).
  - 🟢 **Well-Architected review:** check the IaC against the Azure or AWS pillars: reliability, security, cost, operations, performance (parallel per pillar → report).
  - 🟢 **Cloud migration plan:** map an app's dependencies and propose target services and a plan (profile → agent → report → gate).
  - 🟡 **Live cost and drift report:** compare deployed resources with the IaC and list cost anomalies.
  - 🟡 **Orphaned resource cleanup:** find unused disks, IPs and old snapshots and propose deleting them; every deletion behind a gate.
  - 🟢 **Tagging policy:** add the required tags (owner, cost centre, environment) to every resource in the IaC.
  - 🟢 **Keys to managed identity:** replace connection strings and access keys with managed identities or IAM roles, in code and IaC.
  - 🟢 **High availability and DR review:** zones, backups, failover and recovery targets, with a disaster recovery plan as a document.
  - 🟢 **Policy as code:** Azure Policy, AWS SCPs or OPA rules from the team's written standards.
  - 🟢 **Landing zone scaffold:** subscriptions or accounts, networking, identity and guardrails as IaC.
  - 🟢 **Serverless or PaaS proposal:** which parts of an app could move to functions or managed services, with the trade-offs.
  - 🟢 **Portability review:** where the app is tied to one cloud and what moving would cost.
  - 🟡 **Rightsizing from metrics:** resize from real CPU and memory use, as a PR to the IaC.
  - 🟡 **Reservations and savings plans:** recommend commitments from steady usage.
  - 🟡 **Quota check before a deployment:** check the target subscription or account has room for what the IaC adds.
- **Already covered:** In part. The Audit template (4.6) has the parallel-review → report shape.
- **Open questions:** Azure first, AWS first, or both? Are the reviews checklists the agents follow (a skill, see "Skills usable in flows and agents") or free judgement?
- **Links:** roadmap 4.5, 4.6; ideas "Skills usable in flows and agents"

### Template library: infrastructure

- **Status:** ➡️ Promoted in part (phases 16.6, 16.7); the rest of the catalogue stays here
- **Added:** 2026-11-09
- **Problem:** Writing and maintaining IaC and deployment manifests is a large share of platform teams' work, and none of it has a template.
- **Idea:** 🟢 = repo only; 🟡 = needs a new integration.
  - 🟢 **Generate IaC for an existing app:** Terraform or Bicep for what the app needs (database, storage, app service) (profile → agent → validate loop → PR).
  - 🟢 **Terraform module upgrade:** upgrade provider or module versions and fix deprecations (agent → `terraform validate` loop → PR).
  - 🟢 **Kubernetes manifest review:** resource limits, probes, replicas, PDBs, `securityContext` (audit → fix PR).
  - 🟢 **Helm chart or Kustomize scaffold:** deployment manifests for a service (agent → lint loop → PR).
  - 🟢 **Environment parity check:** diff dev, staging and prod config in the repo and flag gaps (report).
  - 🟡 **Terraform plan review:** run `terraform plan`, explain the changes and flag destructive ones. Needs the state backend; apply always behind a gate, if ever.
  - 🟢 **IaC conversion:** ARM → Bicep, Bicep ↔ Terraform, CloudFormation → CDK, with the same resources.
  - 🟢 **Extract modules:** turn duplicated IaC into reusable modules with inputs, outputs and a README.
  - 🟢 **IaC module docs:** `terraform-docs` READMEs and examples for every module.
  - 🟢 **Network diagram from IaC:** a Mermaid or C4 diagram of networks, subnets, peering and endpoints.
  - 🟢 **Kubernetes upgrade readiness:** find APIs removed in the next Kubernetes version and update the manifests.
  - 🟢 **Slim container images:** multi-stage builds, distroless or minimal bases, non-root users, smaller layers.
  - 🟢 **GitOps setup:** Argo CD or Flux manifests for the repo's services.
  - 🟢 **Configuration management fix:** lint and fix Ansible playbooks, Chef or Puppet code.
  - 🟡 **Import hand-made resources into IaC:** write IaC and import blocks for resources created in the portal. Needs cloud access.
  - 🟡 **Drift remediation:** update the IaC to match intended live changes, or propose reverting the unintended ones.
- **Already covered:** Nothing. 4.4 deterministic tool nodes are where `terraform validate`, `tflint` or `kubeconform` would run.
- **Open questions:** Which IaC tools go in the sandbox image (size, as with the .NET SDK in 4.8)? Do provider plugins need an egress proxy like NuGet's? Is `apply` a non-goal?
- **Links:** roadmap 4.4, 4.8 (egress proxy pattern)

### Template library: security

- **Status:** ➡️ Promoted in part (phases 16.3, 16.4); the rest of the catalogue stays here
- **Added:** 2026-11-09
- **Problem:** The Audit template reports findings once, but common security work (secrets, vulnerable dependencies, IaC misconfigurations, threat models) has no flow that finishes the job.
- **Idea:** 🟢 = repo only; 🟡 = needs a new integration.
  - 🟢 **Security audit (OWASP):** injection, authentication, secrets, unsafe deserialisation; one fact per finding (parallel per category → report). Close to the Audit template.
  - 🟢 **Secret scan and remediation:** move committed secrets to config or a vault reference and list the keys to rotate (scan → gate → PR).
  - 🟢 **Vulnerable dependency fix:** read `npm audit`, `pip-audit` or `dotnet list package --vulnerable` and upgrade with tests (loop → PR).
  - 🟢 **IaC security scan:** public buckets, open security groups, missing encryption, wildcard IAM (scan → fix PR).
  - 🟢 **Threat model:** a STRIDE threat model from the architecture and code (profile → agent → document → gate).
  - 🟢 **SBOM and licence check:** an SBOM, with licences that conflict with the project's flagged (report).
  - 🟡 **Triage scanner alerts:** read Dependabot or CodeQL alerts, drop false positives, fix the real ones. Needs the GitHub security API.
  - 🟢 **Authorisation review:** every endpoint and handler checks who may call it; missing or inconsistent checks listed and fixed.
  - 🟢 **Input validation hardening:** validate and bound every external input (requests, files, messages).
  - 🟢 **Security headers and CORS:** CSP, HSTS, cookie flags and CORS rules for a web app.
  - 🟢 **CI workflow security:** `pull_request_target` misuse, script injection from untrusted input, over-broad tokens, unpinned actions.
  - 🟢 **Cryptography review:** weak hashes, hard-coded keys, insecure randomness, home-made crypto.
  - 🟢 **Security tests:** tests for authentication bypass, injection and access to other users' data.
  - 🟢 **Supply chain check:** lockfiles present and used, versions pinned, typosquatted or abandoned packages flagged.
  - 🟢 **Is the CVE reachable?** For a vulnerable dependency, find whether the code calls the vulnerable function, to rank the fix.
  - 🟢 **Container image scan and fix:** scan the Dockerfile and image (Trivy) and upgrade the base or packages.
  - 🟢 **Security policy:** `SECURITY.md` and a disclosure process.
  - 🟢 **Pen test remediation:** read a pen test report (an uploaded file) and turn each finding into a fix PR or a proposed issue.
  - 🟢 **LLM app security review:** prompt injection, tool permissions, untrusted content passed to a model, output used as code.
  - 🟡 **Leaked secret response:** rotate a leaked key in the vault and update its users. Needs vault access; every rotation behind a gate.
- **Already covered:** In part. 4.4 has a secret scanner and dependency scanner as tool nodes; 4.6 Audit; 6.7 fix PRs from findings; the "Repo healer" idea above.
- **Open questions:** Does a secret found in history (not only the current tree) need a history rewrite, which is out of scope? Are security findings hidden from other workspace members?
- **Links:** roadmap 4.4, 4.6, 6.7; ideas "Repo healer"; `docs/` security model

### Template library: frontend and UX

- **Status:** ➡️ Promoted in part (phases 16.8, 16.9); the rest of the catalogue stays here
- **Added:** 2026-11-09
- **Problem:** Frontend work has many repetitive, checkable tasks (accessibility, translations, performance, tests) that no template covers.
- **Idea:** 🟢 = repo only; 🟡 = needs a new integration.
  - 🟢 **Accessibility audit and fix:** WCAG 2.2 AA with axe in a headless browser, then fixes (loop until axe passes → PR).
  - 🟢 **Internationalisation:** extract hard-coded strings into message files and add a locale.
  - 🟢 **Design system migration:** replace hand-made components and raw colours with the design system's components and tokens.
  - 🟢 **Bundle and load performance:** bundle size, code splitting, lazy loading, image formats, against a budget.
  - 🟢 **End-to-end tests for key journeys:** Playwright tests for sign-in, checkout or the app's main flows.
  - 🟢 **Component stories:** Storybook stories for every component, with their states.
  - 🟢 **Responsive layout fixes:** screenshots at 375, 768 and 1440 px, then fixes for overflow and broken layouts.
  - 🟢 **SEO and metadata review:** titles, descriptions, structured data, sitemap, robots.
  - 🟢 **Mobile SDK bump:** raise the Android target SDK or the iOS deployment target and fix what breaks.
  - 🟡 **Visual regression triage:** sort screenshot diffs into intended changes and bugs. Needs baseline storage.
- **Already covered:** Nothing. This repo's own `web/` checks (axe, layout screenshots) show the pattern.
- **Open questions:** Does the sandbox image ship a headless browser (size, as with .NET in 4.8)? How are screenshots shown at the gate?
- **Links:** roadmap 4.8; rules in `CLAUDE.md` (the same checks this repo runs)

### Template library: data and databases

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Database and data pipeline changes are risky and slow to review, and no template helps with them.
- **Idea:** 🟢 = repo only; 🟡 = needs a new integration.
  - 🟢 **Schema migration with rollback:** a migration for a model change, its rollback, and a test that applies and reverts it.
  - 🟢 **Query review:** N+1 queries, missing indexes and unbounded queries found in ORM code, fixed in a PR.
  - 🟢 **Seed and fixture data:** realistic, non-personal test data for local development and tests.
  - 🟢 **ORM or driver upgrade:** Entity Framework, SQLAlchemy, Prisma, with the migrations and tests passing.
  - 🟢 **dbt models:** documentation and tests (unique, not null, relationships) for every model.
  - 🟢 **Data pipeline review:** Airflow DAGs or Spark jobs for idempotency, retries, partitioning and cost.
  - 🟢 **Schema documentation:** a data dictionary and an ER diagram from the migrations or models.
  - 🟡 **Slow query analysis:** read the database's query stats and propose indexes or rewrites. Needs read-only database access.
- **Already covered:** Nothing.
- **Open questions:** Can the sandbox run a throwaway database (Postgres, SQL Server) to test a migration? Is any access to a real database in scope, and only read-only?
- **Links:** roadmap 4.4, 4.8 (job containers)

### Template library: AI and ML engineering

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Teams building LLM features and ML models have their own repeatable chores (evals, reproducibility, provider upgrades), and they are likely early users of an agent platform.
- **Idea:** 🟢 = repo only.
  - 🟢 **Eval suite for an LLM feature:** write eval cases and a runner for a prompt or agent in the repo.
  - 🟢 **Model or provider SDK upgrade:** move to a new model version or SDK, update prompts and parameters, run the evals.
  - 🟢 **Notebook to pipeline:** turn a Jupyter notebook into a tested, parameterised module.
  - 🟢 **ML reproducibility:** pinned versions, seeds, data versioning and a documented training command.
  - 🟢 **Model and dataset cards:** documentation of intended use, data, metrics and limits.
  - 🟢 **Prompt review:** prompts kept in code checked for injection risk, unclear instructions and duplication.
- **Already covered:** Nothing.
- **Open questions:** Do evals call a model from the sandbox (cost, keys; the sandbox has no model keys today)? GPU work is out of scope?
- **Links:** the "LLM app security review" entry under security

### Template library: documentation and knowledge

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Generate docs (the only docs template) writes reference docs. Teams also need onboarding guides, decision records and docs that stay true over time.
- **Idea:** 🟢 = repo only.
  - 🟢 **Onboarding guide:** a codebase tour for a new developer: where things live, how a request flows, how to run and test.
  - 🟢 **Architecture diagrams:** C4 or Mermaid diagrams generated from the code and config.
  - 🟢 **Decision records from history:** draft ADRs for past decisions found in commits, PRs and code.
  - 🟢 **Docs drift check:** compare the docs with the code and fix what is out of date (scheduled, with the "Repo healer" idea).
  - 🟢 **Docstrings and comments:** public APIs documented in the language's own format.
  - 🟢 **Migration guide:** a guide for users of a library through a breaking release, from the diff between two tags.
  - 🟢 **Translate the docs:** keep docs in a second language in step with the first.
  - 🟢 **FAQ from issues:** answers to the questions asked most in issues and discussions.
- **Already covered:** In part. Generate docs (1.x template) and the Architect's RepoProfile (9.1).
- **Open questions:** Are these new templates, or options of Generate docs?
- **Links:** roadmap 9.1; idea "Repo healer"

### Template library: planning and project management

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Before and around code there is planning work (triage, splitting, estimating, reporting) that agents can draft for people to approve.
- **Idea:** 🟢 = repo only; 🟡 = needs Jira (milestone 7) or GitHub issues.
  - 🟡 **Issue triage:** label, deduplicate, ask for missing details and link duplicates.
  - 🟡 **Split an epic:** stories with acceptance criteria and a suggested order, written back to Jira behind a gate.
  - 🟡 **Bug report enrichment:** add reproduction steps, the suspect commit (`git bisect` in the sandbox) and the files involved.
  - 🟡 **Sprint or release summary:** what shipped, from merged PRs and closed issues, for a non-technical reader.
  - 🟢 **Impact analysis:** what a proposed change touches (code, tests, docs, consumers) and how risky it is, as a report.
  - 🟢 **Tech debt register:** a ranked list of debt found in the code, with effort and impact.
- **Already covered:** In part. Milestone 7 (Jira read, comment, transition; webhook triggers).
- **Open questions:** Creating issues is a write: gate each, or approve the batch? GitHub issues as well as Jira?
- **Links:** roadmap 7.1–7.5; idea "Repo healer" (issue dedupe)

### Template library: compliance and governance

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Audits and policies ask for the same evidence and the same repo hygiene again and again.
- **Idea:** 🟢 = repo only.
  - 🟢 **Repo hygiene standard:** README, LICENSE, CODEOWNERS, SECURITY.md, CONTRIBUTING and issue and PR templates, filled in for the repo.
  - 🟢 **Open-source readiness:** licences, secrets, internal names and URLs, and the docs a public repo needs (what this repo did in #155).
  - 🟢 **Licence headers:** add or fix file headers to the project's licence.
  - 🟢 **Personal data map:** where personal data is collected, stored, logged and sent, for GDPR records.
  - 🟢 **Control evidence:** map SOC 2 or ISO 27001 controls to evidence in the repo (reviews required, scans in CI, access rules) and list the gaps.
  - 🟢 **Accessibility conformance report:** a report against WCAG from the audit above.
- **Already covered:** In part. The audit log (3.7) is evidence for the platform's own runs.
- **Open questions:** Which frameworks are worth templates? Is the output a report only, or PRs that close the gaps?
- **Links:** roadmap 3.7; PR #155

### Template library: performance and reliability

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Problem:** Performance and resilience work needs measurement and careful change, and is often skipped until an incident.
- **Idea:** 🟢 = repo only; 🟡 = needs a new integration.
  - 🟢 **Load test scripts:** k6 or Locust scripts for the main endpoints, with thresholds.
  - 🟢 **Benchmark and optimise:** run benchmarks in the sandbox, optimise a hot path, and show before and after (loop until better or out of budget).
  - 🟢 **Resilience review:** timeouts, retries with backoff, circuit breakers, idempotency, graceful shutdown.
  - 🟢 **Caching review:** where caching would help and what invalidates it.
  - 🟢 **Memory and resource leaks:** unclosed connections, growing caches, missing disposal.
  - 🟡 **Chaos experiments:** experiment definitions (Chaos Mesh, Azure Chaos Studio) for a service's failure modes. Running them needs cloud access.
- **Already covered:** Nothing.
- **Open questions:** Are sandbox benchmarks stable enough to compare (shared CPU)? How long may a benchmark job run?
- **Links:** roadmap 4.8 (job containers and their limits)

### Read-only cloud access per workspace

- **Status:** ➡️ Promoted (phases 19.3, 19.4)
- **Added:** 2026-11-09
- **Problem:** The 🟡 cloud and infrastructure templates above need to read what is deployed (resources, costs, Terraform state), but a run can reach only the repo, GitHub and Jira.
- **Idea:** A workspace connects a cloud account (Azure first: a service principal or workload identity; then AWS) with read-only rights, stored encrypted like the other connections. Agents get read tools (list resources, cost by resource, read state) through an MCP server and never see the credentials. Any change (delete, resize, apply) is a write behind a gate, and may stay out of v1.
- **Already covered:** Nothing. 7.1 sets the per-workspace OAuth and encrypted-credential pattern for Atlassian.
- **Open questions:** A milestone of its own? Is any cloud write in scope, or reports and PRs only? How are costs from the cloud's own APIs kept apart from the run's model cost?
- **Links:** roadmap 7.1, 7.2; mission non-goals; the cloud and infrastructure template ideas above

### Vision: an AI software factory of connected loops, people and agents together

- **Status:** 🔍 Refining
- **Added:** 2026-11-09 · **Refined:** 2026-11-17 (our view of the factory, below) · 2026-11-29 (the plant, its lines and OKRs as raw material, below)
- **Parked:** with the AI software factory vision (2026-11-10). It needs a mission change before it can be a phase: it changes the mission's purpose and its scope beyond a reviewable PR. Its parts that fit the current mission are promoted on their own (Milestones 12–20).
- **Problem:** The mission describes a workflow platform: flows of agents on repos, with gates. The industry in 2026 talks about a **software factory**: one place where work comes in (a ticket, an alert, a schedule), agents specify, build, verify, review, ship and watch it, and people set the intent and approve. Today the platform covers the middle of that line (repo → PR); intake, verification, release and operations live in other tools.
- **Idea:** Make the product an AI software factory: **anything a software team does can be started, run, verified, governed and traced in one place.** The ideas below are its parts, each taken from what Google, Anthropic, OpenAI, GitHub, AWS and others published in 2025–2026:
  - **Intake:** triage and a tracker as the control plane (Symphony, Kiro).
  - **Specify:** a PRD, a spec and a prototype together; spec quality is the bottleneck (Google, Kiro).
  - **Build:** long-running agents with progress artifacts (Anthropic); any vendor's agent as a node (GitHub Agent HQ).
  - **Verify:** evidence before the gate; the grader protected from the agent; evals of the factory itself (Google, Anthropic, OpenAI).
  - **Review:** independent reviewers through several lenses; a review queue with limits (Google SRE, OpenAI).
  - **Ship:** a deploy shepherd with progressive rollout and error budgets (OpenAI, Google SRE).
  - **Operate:** production feedback loops into new work (OpenAI's Perf Factory and Sevbot).
  - **Govern:** earned autonomy per change class, circuit breakers, dry runs, a control plane (Google SRE, GitHub).
  - **Understand:** provenance, "ask a run why", factory metrics (Entire, Osmani's "comprehension debt").
  The line through all of it is Google's "an agent is a model plus a harness": the platform *is* the harness, and the harness is where the product wins, whatever model sits inside.
- **Our view (2026-11-17):** the stages above say *what* a factory covers; this says *how* we think it works, and it comes first when the two disagree.
  - **Teams of people with teams of agents, never agents alone.** Agents cannot get the business context: what the business needs, how reality is changing, what the world looks like. People hold that context, so the factory is built to give them high-quality outcomes, not to remove them. We do not build a "dark factory" where no person writes or reads the code.
  - **The roles shift, and the factory lets them move.** Six months ago a person prompted an agent turn by turn and the agent wrote the code. Now a person gets the spec right, agents do the bulk of the work, and the person comes back to review intent. Where people sit in a loop is a design choice that will keep moving; moving it should be a change to the workflow, not a rebuild.
  - **People do two jobs: spec review and intent review.** At **spec review** engineers make the judgment calls and pick the trade-offs that fit what the team is trying to do, given the context they have. At **intent review** they check that what came out does what was meant, not only that the code is correct line by line. See "Spec review and intent review: the two human checkpoints".
  - **A factory is loops connected together, grown one at a time.** A team does not start by building something massive. It starts with one simple loop, builds more loops and connects them. For example, a business owner describes the outcome they want and feeds it to a **project-builder** loop or a **ticket-to-PR** loop; engineers do the spec review; the loop runs and hands its PR to a **PR-to-merge** loop, where people do the intent review. Designing, connecting and tuning those loops is **loop engineering** (see "Loop engineering: loops as the unit a team builds and connects").
  - **Who starts the work.** Besides the developer, tech lead and platform admin (the mission's personas), the factory serves a **product leader or business owner** who describes an outcome, not a task.
- **Our view, widened (2026-11-29):** the factory is a **plant with production lines**, and its raw material is the company's goals.
  - **Raw material: OKRs.** The company's objectives and key results come in, with other signals (incidents, customer feedback, tech debt). The factory challenges them, plans and designs the work, keeps a roadmap, turns it into tickets, then PRs and merges, and measures whether the key results moved. A line ends when a key result moves, not when a PR merges, and that measurement feeds back to the start. See "OKRs as raw material".
  - **The plant** is what every line shares: access to repos, trackers, documents, data and (read-only) cloud; context and organisation memory; tools, sandboxes and models; policy, budgets and audit.
  - **Production lines** are connected loops: **Strategy** (challenge the OKRs, pick initiatives) → **Planning** (PRD, design, roadmap, tickets) → **Build** (ticket → PR) → **Ship** (PR → merge) → **Operate** (healer, incidents) → **Measure** (key-result progress, back to Strategy). One work-item id follows a goal through every line.
  - **Autonomy is a setting on each station.** A loop may run fully on its own until its goal is reached, and the team chooses where people step in: only to check intent, at every write, or not at all for a class of change. A few floors set by workspace policy can never be turned off. See "Configurable gates".
  - **This changes the "no dark factory" line above.** A loop may run with nobody watching each step where the team chooses, but the factory as a whole keeps people at the goals and the trade-offs: people hold the business context, so the top of the line (strategy, spec review) keeps a person by default, while the bottom (ticket → PR → merge for low-risk changes) may run on its own.
  - **The platform orchestrates; providers stay the systems of record.** Project-management tools, git providers and context sources (SharePoint, Confluence and others) stay tools the platform works with; it never replaces them. See "Providers stay the systems of record".
- **Already covered:** The core: primitives, sandbox, gates, events, budgets, audit (milestones 0–6); SDD (7.5) planned; the template library and Entire ideas above. For our view: triggers that start a loop (7.3, 7.6, 18.1, 18.3), spec review in part (7.8), the PR-to-merge loop in part (18.5, 18.6), the reasons beside the diff (14.2).
- **Open questions:** Does this change the mission's one-line purpose and its non-goals (deploying to production, operating services)? It is a mission change, so it goes into `mission.md` before any phase. Which parts stay integrations (CI, deploy, monitoring) and which become our own? Our view needs these mission changes too: a principle that people and agents work as one team and people keep the judgment calls; spec review and intent review named as the human checkpoints, beside "every change lands as a reviewable pull request"; the business owner as a persona; and the factory defined as connected loops grown one at a time. The 2026-11-29 view adds: OKRs as the factory's input and key results as its measure (the one-line purpose); principle 3 rewritten as configurable gates with policy floors; "providers stay the systems of record" as a principle; leadership as a persona beside the business owner; and read-only business data in scope.
- **Links:** `mission.md`; every idea below; [Google: The New SDLC With Vibe Coding (via Osmani)](https://addyosmani.com/blog/new-sdlc-vibe-coding/); [Inside OpenAI's agentic software factory](https://newsletter.pragmaticengineer.com/p/openai-software-factory); [GitHub Agent HQ](https://github.blog/news-insights/company-news/welcome-home-agents/); [awesome-software-factories](https://github.com/varun1505/awesome-software-factories); [agentpatterns.ai: the software factory model](https://agentpatterns.ai/workflows/software-factory-model/)

### Loop engineering: loops as the unit a team builds and connects

- **Status:** 💡 Raw
- **Added:** 2026-11-17
- **Problem:** The industry now calls it **loop engineering** (a name from 2026): designing, running and improving the loops in which agents plan, act, check the result and try again, with people placed where their judgment matters. Harness engineering makes one agent run reliable; loop engineering makes the whole delivery process reliable. The platform has the parts: the `loop` primitive (1.9), review loops (6.9, 13.3, 13.6), triggers (7.3, 7.6, 18.1, 18.3) and the PR shepherd (18.6). But the unit a team works with is one workflow and one run. Nothing says what a loop is, how one loop hands its output to the next, or whether a loop is getting better. A team cannot see its factory as loops, or follow one piece of work from a ticket-to-PR loop into a PR-to-merge loop.
- **Idea:** Make the loop a named thing a team designs, connects and measures:
  - **A loop has a contract**, written in the workflow spec: what starts it (a ticket moved, a label, a schedule, a PR, another loop's output), what it does, how its result is checked (the evidence pack, review lenses), when it stops (pass, max iterations, budget), where people sit (spec review, intent review, or neither) and what it hands on.
  - **Loops connect by hand-off, not by nesting.** A loop's end can start another workflow with its output as input (a PR, a spec, an issue), as data. Both runs share one **work item** id, so one ticket can be followed through every loop it went through, with the people who decided at each step.
  - **A loop map:** the workspace's loops and how they hand off to each other, drawn as a graph (built from the loops' contracts, not drawn by hand), with how much work sits in each loop and at each human checkpoint.
  - **Measured loops:** for each loop, how often it ends in a pass, how many iterations it takes, what it costs per accepted result, how long people take at its checkpoints, and how often they send work back. A team changes a loop (a better check, a person moved) and sees whether the numbers moved. This builds on "Factory metrics" and the evals.
  - **Start with one loop.** Onboarding offers "your first loop" (ticket to PR on one repo), then suggests the next loop to connect from what the first produces.
- **Already covered:** In part. The `loop` primitive (1.9), an orchestrator in a loop (6.9), triggers (7.3, 7.6, 18.1, 18.3), the PR shepherd (18.6), review and evidence loops (13.3, 13.6, 13.10), circuit breakers for runaway loops (13.7), factory metrics (20.6), `subflow` for reuse within one run. Missing: the loop contract, hand-off between runs, a shared work-item id, the loop map and per-loop numbers.
- **Open questions:** Is a loop a new kind of object or just a workflow with a contract section? Does a hand-off need its own gate, or does the next loop's spec review count? How is one work item followed when a loop splits it (one ticket → three PRs)? Which three numbers per loop come first? How do circuit breakers (13.7) stop two loops from feeding each other forever?
- **Links:** "Vision: an AI software factory" (our view); "Factory metrics", "Circuit breakers", "Triage agent", "PR shepherd", "Production feedback loops"; roadmap 1.9, 6.9, 7.3, 7.6, 13.3, 13.7, 18.1, 18.3, 18.6, 20.6; [agentpatterns.ai: the software factory model](https://agentpatterns.ai/workflows/software-factory-model/); [ShiftAsia: loop engineering, the missing layer](https://shiftasia.com/column/loop-engineering-the-missing-layer-that-makes-ai-coding-agents-work-in-production/); [Isaac Hagoel: loop engineering minus the hype](https://dev.to/isaachagoel/loop-engineering-minus-the-hype-4ibn)

### Spec review and intent review: the two human checkpoints

- **Status:** 💡 Raw
- **Added:** 2026-11-17
- **Problem:** Today a gate is a gate: it shows an artifact or a diff and asks for approve or reject. In our view of the factory, people do two different jobs. At the start they get the spec right and make the judgment calls; at the end they check intent, not every line of code. A gate does not say which job it is for, so it shows the same things for both, and once agents write most of the code, a person asked to read every line of a diff either becomes the bottleneck or approves without reading.
- **Idea:** A gate declares its kind, and each kind shows what that job needs:
  - **Spec review:** the spec (and its prototype, 7.8), the open decisions and trade-offs the agent found, each with options and the agent's recommendation, and the business context it was given (the Jira issue, its acceptance criteria). The person decides, and their decisions are kept with the spec as the reasons for the later work.
  - **Intent review:** the approved spec and its decisions beside the result: each acceptance criterion with the evidence that it holds (13.3, 13.4), where the change departs from the spec and why (14.2), and the diff one click away rather than first. The question asked is "does this do what we meant?"
  - The two are linked: intent review reads the decisions made at spec review, so the person checking intent sees what was decided and by whom.
- **Already covered:** In part. Gates (1.7), spec and prototype together (7.8), the evidence pack (13.3), reasons beside the diff (14.2), the edit share (14.3).
- **Open questions:** Is the kind a field on `gate` or two composites? Must every write go through an intent review, or may a spec review alone cover low-risk loops (which touches "Earned autonomy" and principle 3)? How is "departs from the spec" found: by an agent, so its output is itself to be checked?
- **Links:** "Vision: an AI software factory" (our view); "Spec and prototype together", "Show why each change was made beside the diff at the gate", "Verification gates"; roadmap 1.7, 7.8, 13.3, 14.2

### Project builder: from a business outcome to a new project

- **Status:** 💡 Raw
- **Added:** 2026-11-17
- **Problem:** The factory's first loop is often started by a product leader or business owner, who describes an outcome ("customers can book a demo from the site"), not a ticket. Today work starts from a ticket, a template on a repo or a goal given to the Architect, and the mission's personas are all engineers. Nothing turns an outcome into a project: a PRD, a split into tickets, and a repo or a part of one.
- **Idea:** A project-builder loop: the business owner writes the outcome in plain language; an agent asks the questions it needs and writes a PRD; engineers do the spec review (scope, trade-offs, architecture); the loop then creates the tickets (Jira or GitHub, behind a gate) and, for new work, the repo, and each ticket starts a ticket-to-PR loop. The business owner sees progress by outcome, not by run.
- **Already covered:** In part. A newly created repo (1.12), spec from a Markdown file (7.7), spec and prototype (7.8), GitHub issue tools (18.2), the Architect drafting a workflow from a goal (Milestone 9).
- **Open questions:** Does the business owner need users, sign-in and roles first (see "Users, sign-in and roles")? Is the PRD its own artifact or part of 7.8's PRODUCT.md? Who may approve the tickets it creates? This needs a new persona in `mission.md`.
- **Links:** "Vision: an AI software factory" (our view); "Loop engineering"; "Ticket to production"; roadmap 1.12, 7.7, 7.8, 18.2, Milestone 9

### OKRs as raw material: from company goals to merged changes and back

- **Status:** 💡 Raw
- **Added:** 2026-11-29
- **Parked:** with the AI software factory vision. It needs a mission change: it starts work from company goals instead of a ticket or a repo, reads business data, and serves leadership, none of which the mission covers.
- **Problem:** Work enters the factory as a ticket, a schedule or a request on a repo, so the factory can say a PR merged but not whether it helped the company. Goals are set elsewhere (OKRs in a goals tool, a SharePoint list or a spreadsheet), turned into roadmaps and tickets by hand, and nobody links a merged change back to the key result it was meant to move. A loop told to "run until it reaches its goal" needs a goal it can measure; at the top of the factory, that is a key result.
- **Idea:** Four lines around the build and ship lines, each a loop with its own checkpoints:
  - **Strategy: challenge the OKRs.** Agents read the OKRs from where the company keeps them, with the context they need (repos, documents, product data, past outcomes from memory), and challenge each one: is the key result measurable and measured today, is it realistic given the code and the team's review capacity, does it conflict with another, what would move it. They propose initiatives with their reasoning; leadership decides.
  - **Planning: design and roadmap.** Each chosen initiative goes through the project builder (PRD, design, spec review) and gets a roadmap with dates and dependencies, shown as a Gantt view. The capacity it plans against is people's review time per week and the budget, not agent hours: agents are cheap and parallel, the human checkpoints are the bottleneck.
  - **Tickets: the dashboard.** The roadmap becomes tickets written into the team's tracker (Jira, Linear, GitHub), each linked to its initiative and key result. The platform's dashboard is a view over the tracker joined with runs and PRs, not a second tracker. Each ticket starts a ticket-to-PR loop, which hands its PR to the PR-to-merge loop.
  - **Measure: back to the key result.** After changes ship, the factory reads the key results' numbers from where they live (analytics, the warehouse, the goals tool) and shows progress per objective with the work behind it. A key result that does not move after its initiatives shipped goes back to Strategy.
  - **One thread.** A work-item id links objective → key result → initiative → tickets → runs → PRs → measured change, so anyone can ask "why does this PR exist?" or "what did we do for this key result?".
- **Already covered:** In part: the project builder (idea above), Jira read and write (Milestone 7), GitHub issue tools (18.2), triage on intake (18.3), the PR shepherd (18.6), factory metrics (20.6), and the hand-off and work-item id in "Loop engineering".
- **Open questions:** Which goals tools first, and is a spreadsheet or SharePoint list enough to start? Who approves a challenged OKR, and is that a person outside engineering (needs users and roles)? How is a change credited with a key result's movement when many things move it? How far ahead may the planning line write dates into the tracker? Is the Gantt view ours or the tracker's (Jira Plans, Linear roadmaps)?
- **Links:** "Vision: an AI software factory" (2026-11-29 view); "Project builder"; "Loop engineering"; "Configurable gates"; "Providers stay the systems of record"; "Organisation memory"; "Factory metrics"; roadmap Milestone 7, 18.2, 18.3, 18.6, 20.6

### Configurable gates: people step in where the team chooses

- **Status:** 💡 Raw
- **Added:** 2026-11-29
- **Parked:** with the AI software factory vision. It goes against principle 3 (every push and PR goes through a gate) and the v1 decision that autonomous mode never skips a write gate.
- **Problem:** Autonomous mode (9.7) skips draft approval, but every write still waits for a person. A loop cannot run on its own until its goal is reached, and a team cannot say "on this loop, a person only checks intent at the end" or "docs fixes need nobody". Our view says where people sit will keep moving, but today the platform fixes it.
- **Idea:** Every gate has a **mode**, set on the workflow and bounded by workspace policy:
  - `required`: waits for a person (today).
  - `sampled`: passes on its own when every check in the evidence pack (13.3) and the review lenses (13.6) pass; a person reviews a share of them afterwards.
  - `notify`: passes on its own and tells the owner, who can revert.
  - `off`: no gate.
  - **Conditions** pick the mode per run: the change class (paths, labels, the workflow), a risk score, whether the evidence and reviews passed, the cost so far. "Earned autonomy" is the version where the mode moves on its own from a track record.
  - **Floors** that no workflow can lower: protected branches and production stay `required`, and so do secrets, a change to a protected path (13.5) and the outward step of a lethal trifecta (13.9). The platform's floors are listed in the mission; a workspace may add its own.
  - **Running until done.** With its gates set below `required`, a loop runs until its goal is met (its checks pass, or a key result's target is reached), its budget or iteration cap is hit, or a circuit breaker (13.7) trips, which still pauses for a person.
  - Every gate passed without a person is an audit event carrying the evidence that let it pass, and the console says why the gate opened or waited.
- **Already covered:** In part: Manual and Autonomous modes (9.7), the evidence pack (13.3), protect the grader (13.5), independent review (13.6), circuit breakers (13.7), dry runs (13.8), the lethal trifecta check (13.9). These are the preconditions: a gate can be turned down only once the checks it relies on are trustworthy.
- **Open questions:** Which floors are the platform's and which the workspace's? Does `sampled` need a review queue (who reviews the sample, and how fast)? Can a gate be turned off for a write that leaves the platform (a PR, a Jira change), or only for steps inside a run? How is a bad change that passed on its own rolled back, and does that demote the loop?
- **Links:** "Earned autonomy per change class"; "Spec review and intent review"; "Verification gates"; "OKRs as raw material"; mission principle 3; roadmap 9.7, 13.3–13.9

### Providers stay the systems of record: one adapter per category

- **Status:** 💡 Raw
- **Added:** 2026-11-29
- **Problem:** A factory that starts from OKRs and ends in merged changes touches many systems: goals, trackers, git, documents, data. It is tempting to rebuild them (a ticket board, a roadmap tool, a wiki, a repo host), but teams already have them, their people work in them, and a second copy drifts from the first. Today GitHub and Jira are built in one by one, and there is no general way to add SharePoint, Confluence, Linear or a warehouse.
- **Idea:** **The platform orchestrates; providers stay the systems of record.** Project-management tools, git providers and context sources are tools the platform works with; it never replaces them.
  - **One adapter interface per category:** git (GitHub, then GitLab, Azure DevOps, Bitbucket); tracker (Jira, Linear, GitHub Issues and Projects, Azure Boards); documents and context (SharePoint, Confluence, Google Drive, Notion); data (a warehouse, analytics, the CRM, read-only); goals (Atlassian Goals, Lattice, a SharePoint list or a spreadsheet). GitHub and Jira become the first implementations; document and data sources can come in as MCP servers.
  - **What the platform owns:** the lines (loops, contracts, hand-offs, gate settings), the work-item thread linking items across providers, the organisation memory, and the views no provider has (the line view, mission control, OKR progress with the work behind it).
  - **Writes go to the provider.** A ticket the planning line creates is a ticket in Jira; a date it plans is a date in the tracker. A person who never opens the platform still sees everything where they already work.
  - **Provider content is untrusted input** for the lethal trifecta check (13.9), and credentials stay with the workspace, encrypted and never shown to an agent (as 19.3 plans for cloud).
- **Already covered:** In part: the mission's non-goals (other git hosts later as adapters); "Host repos ourselves", dropped for the same reason; Jira (Milestone 7), GitHub, MCP servers, read-only cloud (19.3, 19.4).
- **Open questions:** Is this a principle in `mission.md` (likely) and a provider category in the tool manifests? Which second tracker and first document source (Linear, SharePoint)? One interface per category, or an MCP server per provider with tools named by convention?
- **Links:** "Host repos ourselves" (dropped); "Read-only cloud access per workspace"; "Lethal trifecta check on every workflow"; "OKRs as raw material"; mission non-goals; roadmap 13.9, 19.3, 19.4

### Organisation memory: what the factory learned, pointing back to its sources

- **Status:** 💡 Raw
- **Added:** 2026-11-29
- **Problem:** Each run starts from the repo, its rules and what the workflow passes in. Decisions made at spec review, the reasons people gave at gates, what was tried and failed, and how past initiatives moved their key results are lost after the run, so the strategy and planning lines cannot learn from them and agents repeat mistakes across repos and teams.
- **Idea:** A memory the platform owns, scoped to the workspace (and to a repo or a line where it applies): decisions and their reasons, outcomes (merged, reverted, key result moved or not), and lessons distilled from gate feedback. Each entry **points to its source** in the provider (the Jira issue, the SharePoint page, the PR) instead of copying it, so the provider stays the record and its access rules still apply. Agents read memory as data through a tool; a person approves what is written to it and can see and remove each entry; every write is audited.
- **Already covered:** In part: repo memory from feedback ("Agent harness", item 8), repo rules as versioned code (15.1), audit (3.7), run history.
- **Open questions:** Who may read which memory (a team's decisions, another team's repo)? How does an entry expire when its source changes? Is it searched by meaning or by links only? What stops a bad lesson from spreading?
- **Links:** "Agent harness: what the inner loop is missing" (item 8); "Repo rules and context as versioned code"; "Providers stay the systems of record"; "OKRs as raw material"

### Ticket to production: the whole lifecycle as one flow

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Parked:** with the AI software factory vision (2026-11-10). It needs a mission change before it can be a phase: its QA (a preview environment), release and watch stages reach deployed environments, beyond v1's reviewable PR. Its earlier stages are promoted on their own (7.7, 7.8, 18.3, Milestone 13, 18.6).
- **Problem:** 7.5 SDD runs ticket → spec → plan → code → review → PR → Jira update. Nothing writes a PRD before the spec, requires tests, follows the PR through CI and QA, or takes the change to production and watches it. The end-to-end story a buyer asks for ("from a ticket to prod") cannot be shown.
- **Idea:** A milestone after 7 that wraps 7.5 into the full chain, each stage a node with its own gate:
  1. **Intake and triage:** the ticket is labelled ready-to-spec, ready-to-implement, needs-info or wait (see "Triage agent").
  2. **PRD:** an agent writes the product requirements (problem, users, success measures, scope) → gate.
  3. **Spec and prototype:** the technical spec and a throwaway prototype on a branch (see "Spec and prototype together") → gate.
  4. **Build and verify:** 7.5's orchestrator, with evidence before the gate (see "Verification gates").
  5. **PR shepherd:** the agent follows the PR until CI is green and answers review comments (see "PR shepherd").
  6. **QA:** end-to-end tests against a preview environment; QA findings go back to the build step.
  7. **Release:** after a person merges, deploy to staging then production behind a gate, rolled out gradually (see "Deploy shepherd").
  8. **Watch and close:** health checks after release, fix-forward or rollback proposed, the ticket closed with links to the PR, the run and the release.
- **Already covered:** In part: 7.1–7.6 for stages 1, 3, 4 and 5; the template library for the pieces (Fix a failing CI build, deployment pipeline).
- **Open questions:** Which CI and deploy systems first (GitHub Actions and Azure, given the team)? Is production deploy in scope at all, or does the factory stop at "ready to deploy" with a human pressing the button? Can 6.3 and milestone 7 move ahead of 6.4–6.8 to show the core chain sooner?
- **Links:** roadmap 6.3, 7.1–7.6; mission non-goals ("merging to protected branches without human approval"); [FDEInterviews: issue-to-production factory](https://fdeinterviews.com/blog/agentic-software-factory)

### Earned autonomy per change class

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Parked:** with the AI software factory vision (2026-11-10). It needs a mission change before it can be a phase: auto-approving writes goes against principle 3 (every push and PR goes through a gate) and the v1 decision that autonomous mode never skips a write gate. 14.3's edit share and 20.5's metrics give it the signal it would need.
- **Problem:** Today every write waits at a gate, whatever the risk. A docs typo and a payments change get the same human attention, so approvers either drown or rubber-stamp. Every company running agents at scale has hit this.
- **Idea:** Autonomy is a level, earned per **change class** and lost on failure:
  - **Change classes** are declared per workspace from paths, labels and the workflow: for example `docs`, `tests-only`, `deps-patch`, `app-code`, `infra`, `security-sensitive`. A run's change is classified by rules first (paths touched, files added), then by an agent for what the rules cannot decide.
  - **Levels** follow Google SRE's L0–L4: L0 the agent only suggests; L1 every write gated (today); L2 gated with an agent pre-review; L3 auto-approved when all verification evidence passes, a person reviews a sample; L4 auto-approved and auto-merged to non-protected branches. Protected branches and production never go past "gated" (mission non-goal).
  - **Promotion ledger:** a class moves up after N changes approved with no edits (see "Measure how much of a change people edited") and no revert within a window; it drops back a level automatically on a revert, a failed deploy or a security finding, and a person can drop it at any time. Every promotion and demotion is an audit event.
  - The console shows a run's class and level, and why the gate opened or waited.
- **Already covered:** In part. 9.7 Manual and Autonomous modes (write gates always enforced); 3.7 audit; the edit-share idea above gives the signal.
- **Open questions:** Who may raise a class's ceiling (admin only)? How long is the window before an approved change counts as good? Is a sample review (weekly audit of random approvals) mandatory at L3 and up? Does the level belong to the workflow, the class, or both?
- **Links:** roadmap 3.7, 9.7; mission non-goals; [Google SRE: Progressive Authorization, L0–L4](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/); OpenAI's risk-classified changes and opt-in auto-approve ([Pragmatic Engineer](https://newsletter.pragmaticengineer.com/p/openai-software-factory)); FDEInterviews (autonomy per change class with promotion and demotion)

### Verification gates: evidence before a person looks

- **Status:** ➡️ Promoted in part (phases 13.2–13.4; the mutation score and pass^k stay here)
- **Added:** 2026-11-09
- **Problem:** A gate shows a diff and asks a person to judge it. Whether the tests pass, whether new code is tested, and whether the analyzers are clean is left to the approver to find out, or to CI after the PR is open. Google's paper puts it plainly: "verification is the line" between vibe coding and engineering.
- **Idea:** A writer's work reaches a gate only with an **evidence pack**, produced by deterministic tool nodes, not by the agent's own claim:
  - build passes; the full test suite passes; new and changed lines are covered, and coverage did not drop;
  - **fail-to-pass per requirement:** for each acceptance criterion in the spec, a test that failed before the change and passes after;
  - analyzers and scanners (4.4, 4.8) show no new findings;
  - optionally a mutation score on changed lines (Meta's mutation-testing work, Stryker, mutmut);
  - **pass^k:** for flaky-prone work, the tests pass k times in a row.
  The gate shows the pack as a stat strip with each check's status beside the diff; a failing check sends the work back to the writer loop instead of to a person. The thresholds are part of the workflow spec.
- **Already covered:** In part. 4.4 deterministic tool nodes; 4.2 typed ports; `loop` exists for retry. No node produces coverage or fail-to-pass evidence, and the gate does not show checks.
- **Open questions:** How is a requirement linked to its tests (ids in the spec and test names)? Coverage tools per language in the sandbox image? What does the gate do when the repo has no tests at all (a "write tests first" step)?
- **Links:** roadmap 4.2, 4.4, 4.8, 7.5; [Google SRE](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/); Anthropic's test-first loop ([Claude Code best practices](https://www.anthropic.com/research/claude-code-best-practices)); FDEInterviews (fail-to-pass, mutation score, pass^k)

### Protect the grader: agents cannot change what judges them

- **Status:** ➡️ Promoted (phase 13.5; sealed tests in 17.3)
- **Added:** 2026-11-09
- **Problem:** An agent told to make the tests pass can edit the tests, weaken an assertion, skip a test, or change the CI config. Anthropic's long-running agent work lists "marking features passing without end-to-end tests" as a main failure mode and tells the agent "it is unacceptable to remove or edit tests"; the FDE guide calls test tampering the first factory failure mode.
- **Idea:** A **gate plane** the writer agent cannot write to:
  - The workflow declares protected paths (tests written in an earlier step, `.github/workflows/`, analyzer config, the evidence thresholds). `repo.write_file` refuses them for writer nodes; a change there needs its own node and its own gate.
  - **Tests first, then frozen:** in a test-first flow, a test-writer node writes the tests, a gate approves them, and they are frozen for the implementer (Anthropic's TDD loop).
  - **Sealed tests:** optionally a holdout set of tests or scenarios stored outside the sandbox the agent sees, run only by the verification node, so the agent cannot fit to them.
  - **Tamper detection:** any attempt to write a protected path is an event, counted per run and per workflow, and shown at the gate.
- **Already covered:** Nothing. Tool rights are per node, but not per path.
- **Open questions:** Path rules in the workflow spec or in a workspace policy? How are sealed tests stored and versioned? Does a writer still see the frozen tests (read) to know what to make pass? Yes by default; sealed tests only for evals.
- **Links:** roadmap 1.6, 4.4; [Anthropic: effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents); FDEInterviews ("protect the grader", sealed-envelope testing)

### Evals for workflows and templates (the factory tests itself)

- **Status:** ➡️ Promoted (phases 17.1–17.5; the canary with 18.1)
- **Added:** 2026-11-09
- **Problem:** A change to a template's prompts, a new model version or a new tool can make results worse, and nobody would know until users complain. Templates have no quality bar (see the template library overview), and 9.10's Architect metrics cover drafts, not runs.
- **Idea:** Evals as a first-class part of the platform:
  - **Golden cases:** per template, a set of real repos at fixed commits with a task and the expected result (tests that must pass, findings that must be found, files that must not change). Google SRE's Bronze/Silver/Gold datasets: a fast set on every change, a full set nightly.
  - **Two kinds of score:** an **output** score (deterministic checks plus an LLM judge with a rubric) and a **trajectory** score from the events log (steps, tool calls wasted, cost, time, gates hit). Google's paper names both.
  - **Replay suite for model upgrades:** before a workspace moves to a new model or provider, the suite runs on both and shows the difference.
  - **Hourly canary tasks:** a small known task runs on a schedule; a failure means the factory, not the user's repo, is broken.
  - A template or workflow version cannot be published if it scores below its previous version (a quality gate for the factory itself).
  - An Evals page: score per template and version over time, cost per passing case.
- **Already covered:** Nothing. 5.7 runs any workflow version; 9.10 measures Architect drafts.
- **Open questions:** Where do golden repos live (fixtures in this repo, or a separate eval repo)? Eval cost budget per night? Is the LLM judge a different provider from the one judged? Can users add their own cases for their own workflows?
- **Links:** roadmap 5.7, 9.9, 9.10; template library overview; [Google SRE: Golden Data, Nightly Evals](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/); [Osmani: output vs trajectory evals](https://addyosmani.com/blog/new-sdlc-vibe-coding/); FDEInterviews (replay suite, canary tasks)

### Independent review through several lenses

- **Status:** ➡️ Promoted (phase 13.6)
- **Added:** 2026-11-09
- **Problem:** A reviewer agent that shares the writer's context, model and assumptions repeats the writer's blind spots (the FDE guide calls this "monoculture"). Google SRE asks for the code-writing agent to be kept apart from the agent that tests or reviews it.
- **Idea:** A `review` pattern (a composite, 6.6) with rules the engine enforces:
  - **Separate harness:** the reviewer starts with a fresh context, read-only tools, and only the spec, the diff and the evidence pack: never the writer's conversation.
  - **Several lenses in parallel:** correctness, security, performance, cloud and infrastructure, accessibility, API compatibility. Each lens is a specialist with its own instructions or skill; a `reduce` merges and deduplicates the findings (4.5). OpenAI runs one domain-specialist reviewer per lens.
  - **Cross-model:** optionally a lens runs on a different provider from the writer (once milestone 8 adds one).
  - Findings go back to the writer loop until none above a severity remain; what is left goes to the human gate as review comments next to the diff.
- **Already covered:** In part. 4.1 parallel, 4.5 reduce, 6.6 composites, 7.5's review loop. Nothing enforces separation.
- **Open questions:** Which lenses ship by default? Does a review count as evidence for earned autonomy (L2)? How many rounds before a person is asked?
- **Links:** roadmap 4.1, 4.5, 6.6, 7.5, milestone 8; [Google SRE](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/); [OpenAI factory](https://newsletter.pragmaticengineer.com/p/openai-software-factory); [GitHub Agent HQ](https://github.blog/news-insights/company-news/welcome-home-agents/) (agent review before a human sees the code)

### Circuit breakers and hard caps

- **Status:** ➡️ Promoted (phase 13.7; the monitor → fix rate limits stay parked with production feedback loops)
- **Added:** 2026-11-09
- **Problem:** Budgets stop a run that spends too much, but not one that loops (the same failing call again and again), oscillates (a fixer and a monitor undoing each other), or writes outside its task. Google SRE names "Agentic Circuit Breakers" as a required control; the FDE guide lists runaway loops as a main failure mode.
- **Idea:** The engine watches each run's events and trips a breaker that pauses the run, with the reason shown in the console banner:
  - the same tool call with the same arguments N times; the same error N times;
  - cost or tokens per step far above the node's average;
  - writes to paths outside the node's declared scope;
  - the same file changed back and forth across turns (oscillation);
  - for factory loops (monitor → fix), a rate limit on issues filed and no fixes against a change shipped in the last hour.
  Caps **refuse rather than warn**: a cap reached is a stop, not a toast. A tripped run can be resumed by a person after reading why.
- **Already covered:** In part. Budgets per run and node (milestone 3), `agents_spawned` and `max_rounds` limits (6.1, 6.2).
- **Open questions:** Thresholds per workspace or per workflow? Pause (resumable) or fail? Do breakers feed earned autonomy (a tripped breaker demotes)?
- **Links:** roadmap milestone 3, 6.1, 6.2; [Google SRE](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/); FDEInterviews (circuit breaker for monitor-fixer oscillation, caps that refuse)

### Dry run for every write

- **Status:** ➡️ Promoted (phase 13.8)
- **Added:** 2026-11-09
- **Problem:** A gate before a code write shows the diff. Other writes (a Jira transition, a comment, a branch protection rule, and later a cloud change or a deploy) are approved blind. Google SRE makes "Mandatory Dry-Run Support" a rule for every agent action.
- **Idea:** Every write tool has a `plan` mode that returns what it would do, without doing it, in a shape the gate can show: "comment on PROJ-12 (text below)", "create 3 issues", "terraform plan: 2 to add, 1 to destroy", "deploy v1.4.2 to 10 % of production". The gate shows the plan; approving runs the same call for real, and the result is checked against the plan. A tool without a plan mode cannot be used behind a gate at L3 or above.
- **Already covered:** In part. 1.7 gates and 3.6 editable diffs for code.
- **Open questions:** Is the plan part of the tool manifest (10.1)? What if the world changed between plan and apply (re-plan and ask again)?
- **Links:** roadmap 1.7, 3.6, 10.1; [Google SRE: Mandatory Dry-Run Support](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/)

### Mission control: every agent and run in one live view

- **Status:** ➡️ Promoted (phase 20.2)
- **Added:** 2026-11-09
- **Problem:** The runs list shows runs one row at a time. When a team runs dozens of flows, each with orchestrated workers, nobody can see what all the agents are doing right now, steer one, or spot the one stuck. GitHub built Agent HQ around "a single command center to assign, steer, and track the work of multiple agents".
- **Idea:** A Mission control page: every live run and its workers as a board (by stage: specifying, building, verifying, waiting, shipping), with what each agent is doing now, its cost so far and its time at the current step. From it a person can pause, cancel, send a message to an agent (see "Steer a running agent"), or reassign a task. It doubles as the wall screen of the factory.
- **Already covered:** In part. Runs list v2 (11.4), Inbox (11.5), the console (11.6), 6.4 (spawned workers live).
- **Open questions:** A new page, or a mode of the runs list? How many live runs before it needs grouping?
- **Links:** roadmap 6.4, 11.4–11.6; [GitHub Agent HQ: mission control](https://github.blog/news-insights/company-news/welcome-home-agents/)

### Governance control plane

- **Status:** ➡️ Promoted (phases 20.3, 20.4)
- **Added:** 2026-11-09
- **Problem:** Limits and budgets exist, but an admin cannot say, in one place, which models, providers, agents, tools, repos and autonomy levels a workspace may use. Enterprises buying a factory ask for this first. GitHub calls its version "your agent governance layer".
- **Idea:** A Governance section in settings: allowed providers and models (and which classes may use which), allowed tools and MCP servers, repos in scope, the ceilings for earned autonomy, protected paths, data rules (no repo content to a given provider), and retention. Policies are versioned like workflows; every run records the policy version it ran under; a change to a policy is an audit event and can be required to pass a gate.
- **Already covered:** In part. Settings v2 (11.7: integrations, models and pricing, limits and budgets); 3.7 audit.
- **Open questions:** Policy as a file in a repo (GitOps) as well as a form? Per workspace only, or an organisation above workspaces?
- **Links:** roadmap 3.7, 11.7; [GitHub Agent HQ: control plane](https://github.blog/news-insights/company-news/welcome-home-agents/)

### Any vendor's agent as a node (bring your own agent)

- **Status:** ➡️ Promoted (phase 10.6)
- **Added:** 2026-11-09
- **Problem:** Teams already use Claude Code, Codex, Copilot's coding agent, Kiro or Devin. The platform's `agent` node drives a model through our own loop and tools, so those agents, and the skills and rules teams built for them, cannot be part of a flow. GitHub Agent HQ runs agents from Anthropic, OpenAI, Google, Cognition and xAI side by side.
- **Idea:** An `external_agent` node (or a provider kind): the platform starts a vendor's agent headless in the sandbox (Claude Code with `-p` and an allowed-tools list, Codex CLI, Copilot CLI), gives it the node's task and the repo, collects its output, events and cost, and applies the same gates, protected paths, breakers and evidence pack. The flow decides which agent does which step; evals compare them on the same golden cases.
- **Already covered:** In part. Milestone 8 adds a second provider (Copilot) through our own loop.
- **Open questions:** How are vendor events mapped to ours (tool calls, reasoning)? Whose keys and licences are used? Is the vendor agent's own permission system trusted, or wrapped by ours (ours, always)?
- **Links:** roadmap milestone 8, 10.1; [GitHub Agent HQ](https://github.blog/news-insights/company-news/welcome-home-agents/); Anthropic's headless fan-out ([best practices](https://www.anthropic.com/research/claude-code-best-practices))

### Spec and prototype together

- **Status:** ➡️ Promoted (phase 7.8)
- **Added:** 2026-11-09
- **Problem:** Google's paper calls spec quality "the bottleneck": a vague spec makes every later step wrong. A spec read as text is hard to judge; a person sees what they wanted only when the feature exists.
- **Idea:** The spec stage produces three things for one gate:
  - **PRODUCT.md:** the problem, users, success measures and scope, with acceptance criteria in a testable form (EARS, "When … the system shall …", as AWS Kiro does).
  - **TECH.md:** the design, the files touched, risks and the test plan.
  - **A throwaway prototype** on a branch (a UI mock or a running spike), to react to.
  The approver can comment on any of the three; the agent revises; the approved spec drives the build, and its criteria become the fail-to-pass checks of the verification gate.
- **Already covered:** In part. 7.5 has spec → gate; the Markdown upload idea lets a person bring a spec.
- **Open questions:** Is the prototype always built, or only for UI work? Is it deleted after the gate? Spec Kit compatibility (7.5) with PRODUCT/TECH files?
- **Links:** roadmap 7.4, 7.5; [Osmani on the Google paper](https://addyosmani.com/blog/new-sdlc-vibe-coding/); AWS Kiro (EARS requirements, gates between requirements, design and tasks); FDEInterviews (PRODUCT.md and TECH.md)

### Triage agent: the tracker as the control plane

- **Status:** ➡️ Promoted (phase 18.3)
- **Added:** 2026-11-09
- **Problem:** A factory needs a steady intake. Issues arrive vague, duplicated or not ready, and a person sorts them before any agent can start. OpenAI's Symphony makes "the tracker the control plane": work enters the factory by moving a ticket.
- **Idea:** A read-only triage workflow on every new issue (Jira or GitHub): find duplicates, ask for missing details, estimate size and change class, and label it `ready-to-implement`, `ready-to-spec`, `needs-info` or `wait`. A label (7.3) starts the matching flow. The triage agent's precision (labels a person later changed) is measured and shown.
- **Already covered:** In part. 7.2 reads Jira, 7.3 starts runs from a status or label.
- **Open questions:** Does triage write labels directly (a low-risk write, earned autonomy) or propose them? GitHub issues as well as Jira?
- **Links:** roadmap 7.2, 7.3; planning templates above; [awesome-software-factories (Symphony)](https://github.com/varun1505/awesome-software-factories); FDEInterviews (triage labels)

### PR shepherd: the agent follows its PR until it is merged

- **Status:** ➡️ Promoted (phases 18.5, 18.6)
- **Added:** 2026-11-09
- **Problem:** A run ends when it opens a PR. Then CI fails, a reviewer comments, main moves on and the branch conflicts, and a person has to pick it up. At OpenAI the agent "babysits" a PR until it is green and addresses review comments.
- **Idea:** After the PR is opened, the run stays alive in a light "shepherding" state: it watches CI, fixes failures (reading the job logs), answers or applies review comments (7.6), rebases when main moves, and reports when the PR is mergeable. Each push goes through the same evidence pack; the human merge stays human.
- **Already covered:** In part. 7.6 (review comments resume the run); the "Fix a failing CI build" template.
- **Open questions:** How long does a shepherd live (a timeout, like gate expiry 11.3)? Is its cost charged to the run? Needs CI log access (🟡).
- **Links:** roadmap 7.6, 11.3; [OpenAI factory](https://newsletter.pragmaticengineer.com/p/openai-software-factory)

### Deploy shepherd: progressive rollout, error budgets, fix-forward

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Parked:** with the AI software factory vision (2026-11-10). It needs a mission change before it can be a phase: deploying to production is beyond v1's reviewable PR.
- **Problem:** Nothing in the platform reaches production. OpenAI gives its deploy agent one instruction: "Handhold this change until it is safely and fully rolled out into production." Google SRE recommends adaptive progressive rollouts and fix-forward over binary rollbacks.
- **Idea:** A deploy step, always behind a gate for production:
  - triggers the team's own pipeline (GitHub Actions, Azure DevOps, Argo CD), never deploys by itself;
  - rolls out in stages (canary → 10 % → 50 % → 100 %) behind a feature flag where the app has one;
  - builds a **per-change dashboard** of the metrics the change could affect, and watches it at each stage;
  - on a regression: pauses, proposes a fix-forward PR or a rollback (a person chooses), and records it;
  - **error budgets:** when a service's budget is spent, the factory stops merging auto-approved changes to it.
- **Already covered:** Nothing.
- **Open questions:** Is this in the mission at all (production is outside v1 today)? Which monitoring sources first (Azure Monitor, Prometheus, Datadog)? Does the factory own feature flags or use the team's (LaunchDarkly, Azure App Configuration)?
- **Links:** mission non-goals; "Ticket to production" above; [OpenAI factory](https://newsletter.pragmaticengineer.com/p/openai-software-factory); [Google SRE](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/); FDEInterviews (canary, auto-rollback, error budgets)

### Production feedback loops: production files its own work

- **Status:** 💡 Raw
- **Added:** 2026-11-09
- **Parked:** with the AI software factory vision (2026-11-10). It needs a mission change before it can be a phase: it operates production services, beyond v1's reviewable PR.
- **Problem:** Today work enters only from a person (a run started, a ticket moved). In a factory, production is also a source of work: regressions, errors, slow endpoints, incidents. OpenAI runs Perf Factory (finds latency regressions, root-causes them, proposes fixes) and Sevbot (gathers incident context and proposes mitigations but never executes them).
- **Idea:** Watchers that turn signals into intake:
  - **Regression watcher:** reads alerts and metrics, deduplicates, finds the change that caused it (provenance trailers), and files a triaged ticket or starts a fix flow.
  - **Incident assistant:** on an incident, collects logs, recent deploys and changes, and proposes mitigations in the console; it never executes them, a person picks one.
  - Safety: rate limits on what watchers file, no filing against a change shipped in the last hour, a breaker on fix-and-revert oscillation, an owner per watcher.
- **Already covered:** Nothing. Needs monitoring integrations (🟡) and scheduled or event triggers.
- **Open questions:** Which signals first (errors from Sentry or App Insights are the simplest)? Is an incident assistant in scope for an open-source self-hosted product?
- **Links:** "Circuit breakers", "Commit trailers"; [OpenAI factory: Perf Factory, Sevbot](https://newsletter.pragmaticengineer.com/p/openai-software-factory); FDEInterviews (monitoring files new deduplicated intake)

### Long-running agents with progress artifacts

- **Status:** ➡️ Promoted (phase 13.10)
- **Added:** 2026-11-09
- **Problem:** Large work (a migration, a whole feature) does not fit one agent context. Agents then declare victory early or leave half-done work undocumented. Anthropic's long-running agents work solved it with artifacts, not bigger contexts.
- **Idea:** A long-running pattern (a template or a `loop` composite):
  - an **initializer** agent writes a `features.json` (each requirement with `passes: false`), an `init.sh` that sets up and smoke-tests the app, and a `progress.md`;
  - each iteration a coding agent starts fresh: reads progress and the git log, runs the smoke test, picks **one** failing feature, implements it, and commits;
  - only the verification node may set `passes: true` (see "Protect the grader"); JSON, not Markdown, because the model is less likely to corrupt it;
  - the loop ends when all features pass or the budget is spent; the console shows features passing over time.
- **Already covered:** In part. `loop` and artifacts (4.3); the checkpointer resumes after a crash (1.3).
- **Open questions:** Does each iteration get its own branch and commit trailer? How does the console show a run of 50 iterations (a progress view instead of 50 steps)?
- **Links:** roadmap 1.3, 4.3; [Anthropic: effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)

### Agent harness: what the inner loop is missing

- **Status:** 💡 Raw
- **Added:** 2026-11-17
- **Problem:** The roadmap's harness work is all around the agent, in the graph: evidence before the gate (13.3), independent review (13.6), circuit breakers (13.7), long-running builds (13.10), repo rules (15.1), skills (15.3), evals (Milestone 17). The loop *inside* one `agent` node (`packages/runtime`, `ClaudeRun._turns`) is still the plainest one: call the model, run each tool call, append the result, repeat up to `max_turns` (50). Read on 2026-11-17, it has these gaps:
  - **No context management.** Every turn sends the whole conversation again, and every tool result stays in it forever. A long node grows until it hits the context window or `max_turns`, and fails.
  - **No prompt caching.** No request sets `cache_control`, so each turn pays full price for the same system prompt, tools and earlier turns. Cache tokens are counted and priced (`call_tokens`), but never asked for.
  - **A transient error ends the node.** `failure()` marks 408, 409, 429 and 5xx (529 overloaded) as `retryable`, but nothing reads that flag: an overloaded API on turn 30 throws away the 29 turns before it.
  - **Running out ends badly.** `max_turns` reached, `max_tokens` hit mid-answer, `pause_turn` and `refusal` all become a generic `Failed`, with no last turn to sum up what was done and what is left, and nothing kept for a rerun.
  - **One setting for every node.** `max_tokens`, `max_turns` and thinking come from the runtime's defaults (`AgentRequest` carries only the model); a node cannot ask for more turns, a bigger thinking budget or a lower effort, though a triage step and a migration need very different ones.
  - **No working memory inside a node.** The agent has no plan or to-do list it can update and the console can show, and no notes file that survives the context being cut; 13.10's progress artifacts do this across iterations of a loop, not within one agent.
  - **No check before "done".** An agent that writes code ends its turn when it says so. The build and tests run only later, as graph nodes (13.3), so a failure costs a full trip back through the loop instead of one more turn.
  - **Nothing learned across runs.** A gate's rejection reasons, a person's edits (14.3) and the review findings are lost after the run; the next run on the same repo makes the same mistakes. 9.9 learns for the Architect's drafts, not for the agents.
- **Idea:** Make the inner loop a harness, provider-neutral where it can be (Milestone 8 must get the same behaviour on Copilot):
  1. **Context management:** clear old tool results first (keeping the call and a one-line stub, with the full result still in the events log and artifacts), then compact the earlier turns into a summary when the context passes a threshold; both shown in the console as events. Prefer the provider's own context editing and compaction where it has them.
  2. **Prompt caching:** a cache breakpoint after the system prompt and tools, and one that moves with the last turn; the console's cost shows what caching saved.
  3. **Retry inside the node:** a retryable error retries the same turn with backoff and jitter (a cap per node and per run, counted in the events), keeping the turns already done; only after the cap does the node fail, still `retryable` so the engine can rerun it from its checkpoint.
  4. **Graceful limits:** near `max_turns` or the budget, the agent gets one last turn to write what it did, what is left and why it stopped, kept as the node's output with an `incomplete` status, not a bare failure; `max_tokens` mid-answer continues the answer; a `refusal` is its own status with its reason.
  5. **Per-node harness settings** in the workflow spec: turns, output tokens, thinking or effort, and the context strategy, within the workspace's policy limits and shown in the node's inspector.
  6. **A plan tool and a notes file:** a `todo` tool whose list the console shows live beside the node, and a scratch notes file in the sandbox the agent reads back after compaction.
  7. **Self-check before finishing:** a node may name a check (a build, a test command, a linter) that the harness runs when the agent says it is done; a failure goes back to the agent as one more turn, up to a cap, before the node ends. The graph's evidence pack (13.3) still runs; this only catches the cheap failures early. The agent cannot change the check (see "Protect the grader").
  8. **Repo memory from feedback:** after a run, the reasons a person gave at gates, their edits and the review findings are distilled into proposed lessons for that repo; a person approves them, and they join the repo's rules (15.1) as data for the next runs, versioned and removable.
- **Already covered:** In part. `max_turns` and cancellation in `ClaudeRun`; tool results capped by the tools (`MAX_SEARCH_RESULTS`, read limits); cache tokens priced (3.1); checkpoints between nodes (1.3); circuit breakers (13.7) for runaway loops; long-running build (13.10) for work across iterations; repo rules (15.1) and skills (15.3) as static context; steering (20.1) adds a turn from a person; evals (Milestone 17) to measure whether each part helped.
- **Open questions:** Which parts belong in the runtime contract (`AgentRun` events such as `context_compacted`, `retrying`, `incomplete`) and which stay inside the Claude runtime? What does Copilot offer for context editing and caching (Milestone 8)? Is the self-check a node setting or always the graph's job? Who approves a repo lesson, and how is a lesson from an untrusted repo kept as data (principle 5)? Each part changes what agents receive, so each needs a real run read step by step (`lessons.md`, rule 1).
- **Links:** `packages/runtime/src/agentic_runtime/claude.py`; "Long-running agents with progress artifacts", "Protect the grader", "Circuit breakers", "Repo rules and context as versioned code", "Steer a running agent", "Model routing and cost per accepted change"; roadmap 1.3, 3.1, 13.3, 13.7, 13.10, 14.3, 15.1, 15.3, 20.1, Milestones 8 and 17; [Anthropic: effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents); [Anthropic: effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)

### Repo rules and context as versioned code

- **Status:** ➡️ Promoted (phase 15.1)
- **Added:** 2026-11-09
- **Problem:** Teams write rule files for their agents (AGENTS.md, CLAUDE.md, `.cursorrules`, Copilot instructions). Google's paper treats the boundary between static context (rules, docs) and dynamic context (what an agent fetches) as "an architecture decision", reviewed in a pull request and versioned like code. It is not clear the platform's agents read a repo's rule files at all.
- **Idea:** Agents read the repo's rule files by default, as data (principle 5): the root file and, as an agent works in a folder, that folder's file (the hierarchy Anthropic recommends for large repos). The console shows which rule files a turn loaded. Workspace rules (from Governance) come first and cannot be overridden by a repo file. Combined with Skills, this is the static context; the evals measure whether a rule change helped.
- **Already covered:** Not known; to check in the agent prompt builder. The Skills idea above covers reusable know-how.
- **Open questions:** Which file names are read (AGENTS.md first, CLAUDE.md, `.github/copilot-instructions.md`)? Size limit? How is a malicious rule file in an untrusted repo contained?
- **Links:** principle 5; "Skills usable in flows and agents"; [Osmani on the Google paper](https://addyosmani.com/blog/new-sdlc-vibe-coding/); [Anthropic best practices](https://www.anthropic.com/research/claude-code-best-practices); [GitHub Agent HQ: AGENTS.md as guardrails](https://github.blog/news-insights/company-news/welcome-home-agents/)

### Model routing and cost per accepted change

- **Status:** ➡️ Promoted (phase 20.5)
- **Added:** 2026-11-09
- **Problem:** Each node names a provider and model by hand. Routine steps (formatting, triage, summaries) run on the same large model as hard ones. And the cost that matters is not cost per run but cost per change a person accepted.
- **Idea:** `model: auto` on a node: a router picks a small, medium or large model from the step's kind and past results (evals), with a fallback to the larger model on failure. Cost is reported per run and **per accepted change** (runs that ended in a merged PR, including the failed attempts before it), per workflow and per change class.
- **Already covered:** In part. Cost per run and models and pricing (milestone 3, 11.7).
- **Open questions:** Rules or a learned router? Does `auto` break reproducibility (the chosen model is recorded per step)?
- **Links:** milestone 3, 11.7; "Evals for workflows"; [Osmani: route routine work to smaller models](https://addyosmani.com/blog/new-sdlc-vibe-coding/); FDEInterviews (cost per accepted change)

### Factory metrics: is the factory working?

- **Status:** ➡️ Promoted in part (phase 20.6; WIP limits per reviewer wait for users and sign-in, and its earned-autonomy parts stay parked)
- **Added:** 2026-11-09
- **Problem:** At OpenAI, PR volume grew about 10× in some systems and human review became the bottleneck. Without numbers on flow, a team cannot tell whether the factory helps or just moves the queue.
- **Idea:** A Factory page (the metrics a factory manager reads):
  - **Flow:** changes in progress per stage, time in each stage, time waiting at gates, the review backlog and its age (Little's law: backlog ÷ throughput = wait).
  - **Quality:** acceptance rate (approved without edits), reverts within N days, escaped defects, evidence-pack failures, attempts to edit protected paths, breakers tripped.
  - **Cost:** cost per accepted change, per workflow, per class, against budget.
  - **People:** gates per approver and their wait; **WIP limits** per reviewer, so the factory stops opening PRs to a person who has too many.
- **Already covered:** In part. Active and waiting time (11.2), cost (milestone 3), the edit-share idea.
- **Open questions:** Workspace admins only, or everyone? Which three numbers go on the home page?
- **Links:** roadmap 11.2, milestone 3; [OpenAI factory](https://newsletter.pragmaticengineer.com/p/openai-software-factory); FDEInterviews (metrics, Little's law, WIP limits)

### Lethal trifecta check on every workflow

- **Status:** ➡️ Promoted (phases 13.9, 20.3)
- **Added:** 2026-11-09
- **Problem:** An agent that has access to private data, reads untrusted input (an issue, a web page, a dependency's README) and can communicate outward can be made to leak the data by a prompt injection. Simon Willison calls this the lethal trifecta. Principle 5 treats content as data, but nothing checks a workflow's combination of rights.
- **Idea:** The validator (and the canvas, 5.6) flags any node or flow that holds all three legs: private data (secrets scope, private repos, internal APIs), untrusted input (web fetch, issues from outside, uploaded files) and an outward channel (web requests, comments, PRs to public repos, email). Such a flow is refused, or must remove one leg, or must put a gate on the outward step. The Governance plane can forbid the combination outright.
- **Already covered:** In part. Principle 5; per-node tool rights; the egress allowlist (10.2).
- **Open questions:** Is each tool's leg declared in its manifest? Does a gate on the outward step make the flow acceptable?
- **Links:** principle 5; roadmap 5.6, 10.2; FDEInterviews (lethal trifecta); "LLM app security review" template

### Ask a run why (chat about a run)

- **Status:** ➡️ Promoted (phase 14.4)
- **Added:** 2026-11-09
- **Problem:** "Why did it write it this way?" is the first question after any agent change, and answering it means reading the whole console. Osmani calls the gap "comprehension debt": code a team owns but no one understands. Entire Sessions lets a person ask about past sessions in chat.
- **Idea:** A chat panel in the run console: a read-only agent with tools over the run's record (list steps, read a turn, read an output or diff, search events) answers questions about the run and links each answer to the turns it used. Later, across runs: "haven't we solved this before?" searches past runs in the workspace, and a new run can start with what earlier runs decided.
- **Already covered:** In part. 11.8 shows agent turns like a chat (display only); the Entire ideas above (trailers, why beside the diff).
- **Open questions:** Who pays for the questions (the run's budget or a workspace budget)? Are secrets redacted from the events log before an agent reads it? Is the answer kept with the run?
- **Links:** roadmap 11.8; the Entire ideas above; [Entire Sessions](https://entire.io); [Osmani: comprehension debt](https://addyosmani.com/blog/new-sdlc-vibe-coding/)

### Steer a running agent

- **Status:** ➡️ Promoted (phase 20.1)
- **Added:** 2026-11-09
- **Problem:** A person watching a run sees it go the wrong way and can only cancel it or wait for the gate. GitHub's mission control is built to "assign, steer, and track" agents.
- **Idea:** From the console or Mission control, a person sends a message to a running agent node. The agent loop checks a message queue between tool calls and adds the message as a user turn (as data, from a named person). Messages are events, kept in the record and the audit log. At a gate, "reply with feedback" sends the step back with the message instead of only approving or rejecting.
- **Already covered:** In part. Gates with edits (3.6); 7.6 (a PR comment resumes the run).
- **Open questions:** What if the message arrives as the step ends (apply to the next step, or reopen)? Who may steer (the run's owner, any member)? Durability across a worker restart (1.3)?
- **Links:** roadmap 1.3, 3.6, 7.6; "Mission control"

### Digital twins of external services for safe testing

- **Status:** ➡️ Promoted (phase 17.6)
- **Added:** 2026-11-09
- **Problem:** Flows that touch Jira, GitHub, Slack or a cloud API cannot be tested or evaluated without touching the real service. The FDE guide describes "Digital Twin Universe" clones of SaaS APIs for factory testing.
- **Idea:** Recorded or simulated twins of the external services the platform talks to (GitHub, Jira, cloud read APIs), used by evals, e2e tests and dry runs. A run can be started against twins only ("rehearsal mode"), so a team sees what a new workflow would do to their tracker and repo before letting it.
- **Already covered:** In part. The e2e suite's fakes (see the local e2e notes).
- **Open questions:** Build our own fakes or record and replay real traffic? How do twins stay in step with the real APIs?
- **Links:** "Evals for workflows", "Dry run for every write"; FDEInterviews (digital twins)

### Users, sign-in and roles

- **Status:** 💡 Raw
- **Added:** 2026-11-10
- **Problem:** The platform has no users. A deployment sits behind an authenticating proxy (mission, v1 decisions), the audit log's actor is "System" or "—" ("names come with sign-in"), and nobody can be told apart. Several roadmap phases name a person: an approver in commit trailers (14.1), who may publish a template (15.2), who sent a message to an agent (20.1), who may change a policy (20.3); and a limit on the gates waiting per approver (from "Factory metrics") needs one.
- **Idea:** Sign-in through the team's identity provider (OIDC: Entra ID, GitHub, Google), workspace members with roles (admin, maintainer, approver, viewer), the actor of every audit event, and gates assigned to people or roles.
- **Already covered:** Nothing. Found while promoting ideas to Milestones 12–20 on 2026-11-10: the phases above work with the workspace as the actor until this exists.
- **Open questions:** Before or after the SaaS deployment (10.5), which needs it for tenants? Does the authenticating proxy's identity (a header) count as a first step? Roles fixed or configurable?
- **Links:** mission v1 decisions; roadmap 3.7, 10.5, 14.1, 15.2, 20.1, 20.3; "Factory metrics"

### Host repos ourselves (a forge for agents)

- **Status:** 🗑️ Dropped
- **Added:** 2026-11-09
- **Problem:** Entire (2026) is building a Git forge for agent-written code, which raises the question of whether we should host repos too.
- **Idea:** None; recorded so it is not raised again.
- **Reason dropped:** GitHub is the v1 host and other hosts come later as adapters (mission non-goals); a forge is a different product. We integrate with forges instead.
- **Links:** mission "Non-goals (v1)"

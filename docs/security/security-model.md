# Security model

This document is for security reviewers, platform operators and contributors. It describes what the platform protects, where the trust boundaries are, which controls exist today, and, just as important, **which do not exist yet**. To report a vulnerability, follow [SECURITY.md](../../SECURITY.md).

> [!WARNING]
> **The API has no user authentication or authorisation yet.** Anyone who can reach the API can read every workspace, store model keys, start runs that spend those keys, approve gates and open pull requests through your GitHub App. Until users, sessions and roles are built, deploy the platform **only** on a private network behind an authenticating reverse proxy. See [§7](#7-known-gaps-and-hardening-roadmap) and the [deployment guide](../operations/deployment.md#4-production-checklist).

---

## 1. Assets

| Asset | Where it lives | Impact if compromised |
|---|---|---|
| Model provider API keys | `connections`, AES-256-GCM encrypted; in worker memory during a run | Spend on the victim's account; access to their provider data |
| Master key | Key file (`MASTER_KEY_FILE`) / KMS | Decrypts every stored model key |
| GitHub App private key | `GITHUB_APP_PRIVATE_KEY_FILE` on API and worker | Mint tokens for every installation: read and write all granted repos |
| Jira grants (access and refresh tokens) | `connections`, AES-256-GCM encrypted, one per workspace; in API or worker memory during a call | Read and write every project of the sites the consenting account reaches, as that person (the platform's project allowlist does not bind a stolen token) |
| Atlassian OAuth client secret | `ATLASSIAN_CLIENT_SECRET_FILE` on the API and the worker | Exchange codes and renew grants as the deployment's app |
| Source code of connected repos | Worker clone, sandbox volume, model provider requests, run events and artifacts | Code disclosure |
| Pull requests and branches | GitHub | Malicious code proposed under the App's identity |
| Run history, artifacts, audit log | Postgres | Disclosure; loss of accountability |
| Host running the worker | Infrastructure | With the Docker socket, full host control |

## 2. Trust boundaries

```mermaid
flowchart LR
    subgraph U["Untrusted"]
        user["Browser / API client"]
        repo["Repository content<br/>(files, READMEs, comments)"]
        model["Model output<br/>(text, tool calls)"]
    end
    subgraph T1["Trusted: application tier"]
        api["API"]
        web["Web"]
    end
    subgraph T2["Trusted, high privilege: execution tier"]
        worker["Worker<br/>(keys in memory, GitHub key,<br/>Docker socket)"]
    end
    subgraph T3["Contained: sandbox"]
        sb["Sandbox container<br/>no network, no credentials"]
        job[".NET restore job<br/>no credentials"]
    end
    subgraph D["Data tier"]
        pg[("Postgres")]
        rd[("Redis")]
    end

    user -- "B1: HTTP (no authn yet!)" --> api
    api --> pg & rd
    worker --> pg & rd
    worker -- "B2: docker exec" --> sb
    repo -- "B3: cloned into" --> sb
    sb -- "tool output = data" --> worker
    worker -- "B4: prompts, code" --> model
    model -- "tool calls (validated)" --> worker
    worker -- "B5: push bundle, open PR" --> gh["GitHub"]
    job -- "B6: HTTPS via egress proxy" --> nuget["api.nuget.org<br/>registry.npmjs.org<br/>pypi.org"]
```

| Boundary | What crosses it | Main controls |
|---|---|---|
| **B1** client → API | All user actions | Input validation (Pydantic), CORS. **No authentication yet**: rely on the network and the proxy. |
| **B2** worker → sandbox | Tool commands and their output | Fixed command shapes, strict tool arguments, sandbox hardening (§4.3), output treated as data |
| **B3** repository → sandbox | Untrusted files | Shallow clone by the worker over https only (other transports refused), no prompts, system and user git config ignored; git in the sandbox runs with hooks and fsmonitor disabled; checkout read-only to agents |
| **B4** worker ↔ model | Instructions, code as input, tool calls | Instructions/data separation; per-node tool grants; output schema validation; policy limits |
| **B5** worker → GitHub | Branches, PRs | Human gate before every push/PR; create-only push; short-lived installation token |
| **B6** restore job → a package registry | Package downloads for a .NET lint (4.8) and a Node or Python restore (13.2) | One internal Docker network per registry (`agentic-nuget`, `agentic-npm`, `agentic-pypi`), each with its own allowlisting proxy (`CONNECT` to that registry's hosts on port 443 only: `api.nuget.org`; `registry.npmjs.org`; `pypi.org` and `files.pythonhosted.org`; every other host refused and logged), so a job for one registry cannot reach another; the platform's package config only (the repo's `nuget.config`, `.npmrc`, `.yarnrc`, `pip.conf`, `uv.toml` and `[tool.uv]` sources are never read); no credentials in the job; a Node or Python restore runs no repo code (scripts off, wheels only, no vendored yarn); the build that follows has no network, and so do the tests (13.3: `build.test` runs a module's test script or pytest in a job on network `none`, from the caches the restore filled, so a test that reaches the network fails; 13.4's base run executes the change's own test files on the base tree the same way, in a job on network `none` in a directory under the staging directory, outside the checkout and every worktree, and a coverage run installs a pinned coverage.py wheel from the image offline); `build.restore` and `build.test` are a tool node's or a gate's evidence step's, never an agent's; `build.smoke` (13.10) runs a script of a writer's tree (`init.sh`) in a job on network `none` after the restore, with a time limit, and its output tail is capped, redacted and handed on as data, and only the engine's verify step calls it |

## 3. Threat model (STRIDE)

| Threat | Example | Controls in place | Residual risk |
|---|---|---|---|
| **Spoofing** | A caller acts as another user | None at the application layer yet | **High** until auth ships; mitigate with SSO at the proxy |
| | Forged GitHub install callback links another account's installation | Single-use, 10-minute `state`; installation checked with the App JWT | Medium in multi-workspace setups: see gap G3 |
| **Tampering** | Rewriting history to hide an action | Append-only `run_events`, `run_artifacts`, `workflow_versions`, `audit_events` (DB triggers on the last two) | A database superuser can still alter rows; restrict DB credentials |
| | Agent pushes to `main` or force-pushes | Push may only create `agent/<run>/<node>`; human gate first; platform never merges | Protect `main` on GitHub too |
| | Approver sees one diff, a different one is pushed | Gate commits the approver's edits itself; PR built from those branches | — |
| **Repudiation** | "I never approved that" | Approvals and audit rows written in the change's transaction | `decided_by` / `actor_id` are empty until users exist |
| **Information disclosure** | Model key in logs or events | Encryption at rest, redaction filter, key used only by the run's client, only last 4 chars shown | Process memory on the worker |
| | Secret found by the scanner reaches the report | gitleaks `--redact`; report model has no field for the match | — |
| | Prompt injection exfiltrates code | Sandbox has no network; agents have no network tools | Code is sent to the model provider by design: choose a provider and region per your policy |
| | A repo's MSBuild code exfiltrates during a .NET restore (4.8): restore and build run the repo's targets and analyzer DLLs | Restore jobs reach `api.nuget.org` only, through the proxy; no credentials in the job; the build has no network; refused hosts are logged | Data could be encoded in requests to the NuGet API itself; the job holds only the repo, which the sandbox already has. Leave .NET lint out of workflows (or the egress proxy out of the deployment) where that matters |
| | A repo's install script, `setup.py` or package config exfiltrates, or points a restore at another host, during an npm or PyPI restore (13.2) | The restore runs no repo code (`--ignore-scripts`, `--no-build`, no `yarnPath` or `.pnpmfile.cjs`), reads only the platform's package config, and reaches only that registry's hosts through its proxy; lifecycle scripts, builds and tests run afterwards in jobs with no network (13.3); a writer's branch is built from a `git archive` of its committed tree in a directory under the staging directory, never in the checkout or a worktree; test names and messages are capped and handed on as data, and a JUnit, TRX or Cobertura file with a DTD or entity is refused, and only counts, capped test names, paths and line ranges leave the sandbox (never a coverage file or a job's output); refused hosts are logged; `build.restore` and `build.test` are called only by a tool node the author drew or by a gate's evidence step the engine runs | Data could be encoded in requests to the registry itself (a package name in a URL); the job holds only the repo, which the sandbox already has. Leave `build.restore` out of workflows (or an egress proxy out of the deployment) where that matters |
| **Denial of service** | Runaway agents or loops spend money | Policy ceilings, optional hard budget, approval TTL, `MAX_ATTEMPTS` | No API rate limiting yet |
| | Fork bomb or memory exhaustion in the sandbox | PID, CPU and memory limits; `noexec` tmpfs | Disk usage of volumes is not capped |
| **Elevation of privilege** | Sandbox escape via a container breakout | Non-root, no capabilities, `no-new-privileges`, read-only root | Shared kernel with the host: use gVisor/Kata (phase 10.2) |
| | Worker compromise → host | — | The worker holds the Docker socket: treat its host as dedicated |
| | Malicious spec runs code | No code in specs; CEL expressions only; fixed tool set | Plugin nodes (10.1) will need their own sandbox |

## 4. Controls

### 4.1 Secrets

- **Envelope encryption.** A per-workspace 256-bit data key, wrapped by a master key behind a `KeyProvider` protocol. Secrets are encrypted with AES-256-GCM, a random 96-bit nonce, and associated data `agentic-secret:<workspace>:<connection>:<provider>`, so a ciphertext moved to another row fails to decrypt.
- **Minimal exposure.** A key is verified once with the provider before it is stored; only its last four characters are ever returned. It is decrypted when a run starts, held in a `SecretStr`, used only by that run's client, and registered with the redactor while held.
- **Redaction.** `RedactingFilter` on log handlers and `redact()` on event payloads replace any live secret (8+ characters) with `[REDACTED]`. A test fails the build if a key appears in a run's events or logs (`test_no_secret_leak.py`).
- **No personal tokens for repos.** GitHub uses an App; installation tokens are short-lived and minted on demand. The token reaches git through environment variables only, never argv, URLs or files.
- **Personal GitHub tokens for Copilot (8.2).** The one exception: a person who wants Copilot connects their own GitHub account, because a Copilot subscription belongs to one person and GitHub's terms allow a login to be used by one person only. Their user token is stored encrypted like a model key (a table of its own, one row per person, no hint) and refreshed under a row lock. A run records which connection it uses (`runs.copilot_connection_id`) and reads only that token: never the company App's, never another person's, and a run with no starter cannot use one. The token goes only to the Copilot SDK's client; it is registered with the redactor, passed to no tool, event, artifact or sandbox environment, and a test fails the build if it appears in a run's events, logs or audit entries. The SDK's built-in shell and file tools are turned off, its permission requests are answered from the node's tool grants, and anything not granted is denied and logged. A token GitHub refuses fails the run with a fixed code and marks the connection "Needs attention". Connecting, removing and a refusal are audit entries.
- **Jira grants.** A workspace's Atlassian grant is stored like a model key, with no hint (its tokens rotate). Its tokens are never returned by the API, put in a redirect, an audit entry or a log line; the client's errors carry a status code, never a response body. Atlassian's consent is per site, so the platform keeps its own list of allowed projects per site and checks it on every Jira call. The consent's `state` is random, single use and expires after 10 minutes.
- **Jira tools (7.2).** Agents only read Jira; a comment or a transition is a tool step after an approval gate, and validation refuses a workflow that gives an agent a Jira write or puts no gate before one (and, for a comment, a gate that does not show its text). Every call checks the project allowlist before calling Jira and again on the project Jira returns; a search is wrapped in the picked projects and its results filtered again. Issue text reaches agents as tool results (data), converted to Markdown with no HTML. Tool errors carry a fixed code, never Jira's response or a token. The worker holds a token only for the length of a call.
- **Jira webhook deliveries (7.3).** `POST /jira/webhooks` is public by necessity (Jira must reach it), so it trusts nothing it is sent until the delivery's JWT checks out: `HS256` only, signed with the deployment's Atlassian client secret, issued by its client id and not expired. A delivery that fails is refused with `401` before its body is parsed or anything is stored. The site comes from the verified claims and the workspace from the webhooks the platform registered there, never from the URL. A body over 1 MB is refused. Only ids, the project, the status moved to and the labels added are read: the issue's text never reaches a run, whose input is the issue key (it reads the issue as data through `jira.getIssue`). Nothing from a payload is logged. Projects not picked are dropped; a retried delivery is recognised by its id; a move a run made itself starts no run, so a workflow cannot start itself in a loop; and every write the started run makes still waits for an approval.
- **Fakes are refused in production.** `AGENTIC_ENV=production` refuses the fake GitHub App, the fake Atlassian and the fake key check.

### 4.2 Agents and prompt injection

Repository content, earlier outputs, tool results and user text are **data**, never instructions:

- Role and instructions form the system prompt; the run's input is placed in a user turn inside an `<input>` block marked as data; tool results are `tool_result` blocks.
- The only user-written text in a template's instructions (`extra_instructions`) is set apart in its own block.
- Tools are granted per node. Audit agents get read-only tools. Arguments are validated strictly; unknown arguments are refused.
- Typed outputs are validated against JSON Schema with local references only, so validation never fetches a URL.
- A repository's rule files (`AGENTS.md` and the like, 15.1) are repo content, so they are data too: the worker reads them once at the base commit (tracked files only), and every agent gets them quoted between `<repo-rules>` tags, framed as conventions for code style and commands, never as a change of its task, tools, gates or egress. A closing tag inside a file is broken so it cannot end its quote. What an agent may do is decided by the engine (granted tools, gates, the egress allowlist, the trifecta check, which counts the files as a repo read), whatever text it reads. The workspace's own rules are written by its team and are instructions; a workflow can turn the repo files off (`repo_rules.load: false`). No audit row or event holds rule text.
- A published skill (15.3) is instructions, not data: a person on the team imports and publishes it, as with the workspace's rules. It reaches only the agent node it is pinned to, through the platform's `skills.load` and `skills.read_file` tools, quoted and framed as guidance below the node's own instructions and the workspace rules. A skill cannot grant a tool, open a gate or widen egress: the engine enforces those whatever an agent reads, `skill_tool_not_granted` makes the workflow's author grant each tool a skill needs, and the trifecta check counts a skill as a private-data leg. Its scripts are stored and copied read-only into the sandbox but never run. No event, audit entry or log carries skill text.
- Even a fully hijacked agent can only: read the repo copy, write on its own branch inside the sandbox, and produce text. Anything leaving the sandbox goes through a human gate.

### 4.3 Sandbox

| Setting | Value |
|---|---|
| Network | `none` |
| Root filesystem | read-only |
| Capabilities | all dropped |
| `no-new-privileges` | on |
| User | non-root sandbox user (uid 1000) |
| `/tmp` | tmpfs, `noexec,nosuid`, 64 MB |
| Limits | memory, CPU and 256 PIDs per container |
| Checkout | owned by root: readable, not writable, by agents |
| Writers | one git worktree and branch each; git runs with a fixed safe configuration |
| Image | Alpine pinned by digest; scanners pinned and verified by sha256; offline OSV database; the .NET SDK copied from Microsoft's image pinned by digest; c8 (13.11) from a committed lock whose packages are checked against their `integrity` hashes, run inside the offline test job; coverage.py as one wheel checked against its sha256 |
| Lifecycle | labelled `agentic.run_id`; removed at run end; a fresh sandbox per resumed attempt |
| Job containers (4.8) | same image, user, read-only root, capabilities and `no-new-privileges`; 2 GB, 2 CPUs, 512 PIDs, their own 256 MB `/tmp`; work under the staging directory only; network `none`, or (a NuGet restore) the internal network of the egress proxy; removed when the job ends, labelled like the sandbox |

### 4.4 Data integrity and audit

- Append-only tables with database triggers refusing `UPDATE`/`DELETE` on `workflow_versions` and `audit_events`.
- Audit entries are written in the same transaction as the change: one exists if and only if the change was committed.
- Every run keeps its exact spec, workflow version, frozen limits and logged prices.

### 4.5 Supply chain

- `uv.lock` and `pnpm-lock.yaml` are committed; CI installs with `--frozen` / `--frozen-lockfile`.
- Sandbox scanners are downloaded at build time from pinned releases and checked against sha256 digests for amd64 and arm64.
- Python services run as uid 10001 and the web server as `node`, both non-root.
- Generated artifacts (JSON Schemas, OpenAPI client) are checked for drift in CI.

## 5. Data flows to third parties

| Data | Sent to | When |
|---|---|---|
| Repository source code, file listings, scanner findings, agent instructions | The workspace's model provider (Anthropic) | Every agent turn |
| Repository source code, file listings and agent instructions, for a run started on a person's Copilot | GitHub Copilot (its models), under that person's subscription | Every agent turn of that run |
| Branches and pull request text | GitHub | After an approved gate |
| A run's record (steps, cost, gates, pull request; prompts only if opted in) | The run's own GitHub repo, branch `agentic/runs/v1` | Only when the workspace or workflow opts in and the approver ticks the record at the gate |
| Repository list and metadata | Read from GitHub | Listing repos, cloning |

The platform sends no telemetry to the project or to any third party. Next.js telemetry is disabled in the image.

## 6. Operator responsibilities

The platform cannot secure these for you:

1. Put API and web behind an **authenticating** reverse proxy (OIDC/SAML SSO) on a private network.
2. Generate a unique master key per environment, store it in a secret manager, and **back it up apart from the database**.
3. Register **your own** GitHub App with the least permissions you need, install it on chosen repositories only, and protect default branches with required reviews.
4. Run workers on dedicated hosts or nodes; prefer a sandboxed container runtime (gVisor `runsc` or Kata) and restrict worker egress to GitHub and your model provider.
5. Change all default credentials (`POSTGRES_PASSWORD`), enable TLS to Postgres and Redis, and keep both off the public network.
6. Set `AGENTIC_ENV=production` and leave `AGENTIC_GITHUB`, `AGENTIC_JIRA` and `CLAUDE_KEY_CHECK` at their real values.
7. Rotate the GitHub App private key and model keys on your usual schedule; keep the audit log.
8. If you offer Copilot, register your own OAuth app for personal connections, and have each person use their own Copilot seat: do not connect one shared account for a team, which GitHub's terms do not allow. Offering Copilot from a hosted multi-tenant service needs GitHub's written confirmation first.

## 7. Known gaps and hardening roadmap

| ID | Gap | Severity today | Mitigation until fixed | Planned fix |
|---|---|---|---|---|
| G1 | No users, sessions or roles; every endpoint is open | **Critical** if exposed | Private network + SSO proxy; restrict who can reach the API | Users and auth phase (see [`TODO.md`](../../TODO.md) §1) |
| G2 | Approvals and audit entries have no actor | Medium | Proxy access logs | With G1 |
| G3 | `/github/setup` checks the installation belongs to the App, not that the browser user can access it | Low with one workspace; medium with several | Single workspace; trusted users only | OAuth during install + `GET /user/installations` check (`TODO.md` §2) |
| G4 | Installation tokens cover every repo of the installation with all App permissions | Medium | Install the App on few repos; minimal App permissions | Per-run tokens scoped to one repo and the permissions needed (`TODO.md` §3) |
| G5 | Worker uses the host Docker socket | High (host-level privilege) | Dedicated VM/node for workers; rootless Docker or a sandboxed runtime | Production isolation with gVisor/Firecracker (phase 10.2) |
| G6 | Worker egress is unrestricted | Medium | Network policy / firewall to GitHub and the provider | Egress allowlist (phase 10.2) |
| G7 | No API rate limiting or request size limits beyond defaults | Medium | Limits at the proxy | Not yet planned |
| G8 | No retention policy for events, artifacts and checkpoints | Low | Manual archival | Not yet planned |
| G9 | Master key is a local file | Medium | File from a secret manager, mounted read-only | Cloud KMS `KeyProvider` (phase 10.5) |
| G10 | No distributed tracing for incident response | Low | Structured, redacted logs | OpenTelemetry (phase 10.3) |

## What a run record publishes (14.5)

A workspace or workflow can opt in to have each run on a GitHub repo write a short record of itself to the orphan branch `agentic/runs/v1`. Anyone who can read the repo can read it, so what goes in it is limited by the platform, not by the agent:

- **Opt-in, twice.** Both the record and the prompts are off by default. Even when on, approving a pull request never pushes the record: the approver ticks it as its own item at the gate (`approve_writes`), and a report-only run stops at its own gate, "Push the run record?". Rejecting that gate or letting it expire ends the run `completed` with nothing pushed.
- **Published.** The run's id, trigger, workflow ref, provider and models, repo, base; each step's status, active time and usage; each gate's decision, time, edited paths and line counts, check statuses and finding counts; the branches' commit subjects and SHAs, the pull request's URL, and the outcome of each write check; counts of protected-path attempts and breakers.
- **Not published, ever.** Secrets and tokens, file contents, diffs, agent output, names and emails (approvals are `workspace`).
- **Only with `include_prompts`.** Each agent step's instructions and input, and approvers' comments, 16 KB each. The gate warns when the repo is public. Prompts can hold anything a person typed: turn this on only for a private repo, or where the prompts are safe to publish.
- **Redaction.** Live secrets, then token-shaped strings (`agentic_secrets.patterns`: private keys, bearer, GitHub, Anthropic, OpenAI, AWS, Slack, JWT, Atlassian tokens) become `[REDACTED:<kind>]` in every string of the record, before the gate's preview and before the push. A secret that matches no pattern and is not a live secret is not caught: commit subjects and prompts are agent- and person-written.
- **Rendering.** `summary.md` is written by the platform; agent- and repo-written strings are in code spans, so they never render as links, images or HTML.
- **The push.** Done by the worker with the installation token, outside the sandbox, which never holds it. Never forced, never rewrites history, bounded to 1 MB (`record.json`) and 64 KB (`summary.md`). The token appears in no event, log or error: failures are a fixed code (`push_refused`, `push_failed`, `retries_exhausted`).
- **Audited.** `workspace.run_record_changed` (before and after), `gate.approved` with `approved_writes`, and `run_record.pushed`, `run_record.skipped` and `run_record.failed` with codes and paths only.
- **Not covered.** The platform never deletes or rewrites a record, and retention (20.4) does not reach it: the repo belongs to the team, which removes records with its own tools. Records are not signed.

## Asking a run why (14.4)

A person can ask a read-only agent about a run's record. The agent reads the run's steps, turns, outputs, diffs and events, which can hold anything the run saw:

- **Pattern redaction.** On top of the live-secret redaction of the run's own events, every tool result and the stored answer pass a pattern redaction: private keys, bearer tokens, GitHub, Anthropic, OpenAI, AWS, Slack and Atlassian tokens and JWTs become `[REDACTED:<kind>]`.
- **It cannot reach another run.** The `run` tool server is built per run, is read-only, takes no run or workspace argument, and cuts the record at the `as_of_seq` of the question. Its tools are not grantable to a workflow's agents.
- **Bounded.** 20 tool calls, 180 s, 2000 characters of question and 256 KB of tool output; the cost is the workspace's, never the run's.
- **Audited.** `run.question_asked` records the question id and provider, never the text.
- **Data.** The question and the record are data for the agent, and the answer is rendered as text in the console (rule 11).

## Protected paths (13.5)

An agent that is told to make a check pass can change what the check reads. The platform protects what judges a writer, in the tools, not in instructions:

- **What is protected.** CI (`.github/workflows/**`, `.github/actions/**`) and analyzer and scanner config (`.editorconfig`, `*.globalconfig`, `*.ruleset`, `Directory.Build.props`/`.targets`, `ruff.toml`, `biome.json`, `.shellcheckrc`, `.gitleaks.toml`, `.gitleaksignore`) are protected for every writer, always, at any depth. A workflow adds patterns, and the files an earlier writer's approved work holds (the tests of a test-first flow) are frozen for the writers that start from it. Only a node named in the workflow's `allow`, with a gate after it, may change a protected path.
- **Where it is enforced.** `repo.write_file` refuses before it writes; `repo.commit` refuses the whole commit if a staged path (both sides of a rename, a write through a symlinked directory) is protected. The refusal is the same on both providers and for orchestrator tasks. A person's edits at a gate and the engine's own commits are not checked.
- **What is shown.** Every refusal is a `protected_path_refused` event (path and rule, never content), counted on the run and listed at the gate with the protected files marked in the diff.
- **What is not covered.** Analyzer settings inside a `.csproj` and suppressions written in code (`# noqa`, `#pragma warning disable`) are not protected paths; the evidence step lints by the run's base analyzer config files, which covers a relaxed `ruff.toml`, `.editorconfig` or `[tool.ruff]`, and the reviewers of 13.6 are meant to catch the rest. Sealed tests outside the sandbox are 17.3.

## What approving does (13.8)

A person approves what they were shown, and nothing else is written. Before a gate pauses, the engine asks each outward write it guards (a pull request, a new repo, a Jira comment, a Jira move) for its plan: the write's own tool works out what it would do, with the code it uses for the real call, and writes nothing. The gate shows each plan (the comment text as it will be posted, the status the issue will move from and to, the branch and base of the pull request). After the approval, and before the first write of the batch, the engine plans every write again and compares: if the issue was moved, the branch changed, the repo name was taken or a move is no longer offered, the step fails `plan_stale` and nothing is written, not even the first write. Each write also carries its plan's preconditions (`expect`), which the tool checks itself. A result that differs from its plan after the write is flagged in the run's events (`write_checked`) and in the audit log (`write.not_as_planned`, `write.plan_stale`). A plan carries comment and pull request text written by agents and people, so it is shown as text or sanitised Markdown, never as HTML, and never holds a token. A run paused before 13.8 has no plans: approving it fails `plan_missing` rather than write what nobody was shown, and "Rerun from the gate" plans again.

## Circuit breakers (13.7)

- **What they catch.** An agent calling the same tool the same way again and again, repeating the same error, a step costing several times its node's usual cost, a write outside the paths the node declared, and a file rewritten back and forth. Each pauses the run before more is spent or written.
- **A cap refuses.** A write outside a node's declared `paths` never lands: the watch pauses on the `tool_call`, and `repo.write_file` and `repo.commit` refuse it too, so no provider's event order can let it through. No setting turns a breaker off; a workspace or workflow tunes a threshold within a platform range.
- **What a person sees.** The reason, the tool and its arguments (cut short), the error text, the path or the cost, as text. These are model and repo output, so they are data: the resumed agent gets them between tags in a "# Paused before" section, never as instructions. Events and audit rows hold hashes and counts, never file content.
- **Who decides.** Resume and Cancel run only, through the approval endpoint, recorded in the audit log (`breaker.resumed`, `breaker.cancelled`). A pause nobody answers expires and cancels the run (`breaker.expired`).

## Independent review (13.6)

A reviewer that shares the writer's framing agrees with it. The platform runs reviewers that start fresh, and enforces that on the node, in the engine, not in instructions:

- **Review agents are read-only and independent.** An agent with `review` has only the repo read tools, no artifact tools, no `reads`, and a typed findings answer (`invalid_review` refuses anything else). Its input is built by the engine from the spec, the writer's diff and the evidence pack, never from the writer's or the synthesizer's narrative, and its reads come from the writer's committed work in git refs, never a worktree or a server the writer controls.
- **Findings are model output.** They are shown as text (never HTML), sent to a writer as data under `## Review`, and never approve anything: the platform's rules and a person at the gate decide.
- **Pull request notes neutralise mentions.** What is left of the review after an approval goes into the pull request body as `## Review notes`; the engine removes HTML tags, puts a zero-width joiner after every `@` so a finding cannot notify a user or team, and caps the text. The notes are written by the engine, not by an agent, and no review text reaches the body any other way.
- **A lens that fails never passes work.** A lens that could not run is shown as a failed check and pauses the gate for a person; it does not count as a clean review.
- **What is not covered.** Findings are a model's opinion: a review reduces what reaches a person, it does not prove the change correct. Posting findings on the pull request as line comments is not done (14.2, 18.6).

## Team tools (15.4)

A team's tool URL is an address a person typed, so the platform fetches it with one guarded client (worker and the API's test route): https only, DNS resolved once and the connection pinned to that address, loopback, private, link-local, CGNAT and reserved addresses refused unless an operator lists them in `USER_TOOLS_ALLOWED_NETWORKS`, cloud metadata addresses never allowed, no redirects, size and time caps, and a fixed set of error codes instead of the remote's text for transport failures. The connection's secret is encrypted with the workspace key, is write-only, and is redacted from answers, events, audit rows and logs. A tool that writes runs only after a gate with a plan the platform built from the request, and the check afterwards compares what was sent. Not covered: a malicious service can still return misleading data (it is data, never instructions), and a retried MCP write is not deduplicated by an idempotency key.

## MCP resources and prompts in flows (15.9)

A granted resource is data from a server the team connected. The agent reaches it only through `resources.read`, which checks the node's own grants (not the agent's claim), rebuilds a template URI from the matched values so nothing extra reaches the server, quotes the text as data with its closing tag broken, caps it, and answers fixed codes, never the server's words. A grant counts as both private data and untrusted content in the trifecta check, so a gate must stand between it and an outward step. Grant values are chosen by the agent, so a template grant also lets it put text into a request to the server that hosts the resource; grant only servers you trust with that.

A team prompt is a copy a person read, edited and published; it ranks as the node's own instructions and cannot add tools or remove gates. A server's later change reaches a flow only through a new published version that the workflow is moved to. Captured text with hidden characters or HTML comments is refused. No event, audit row or log holds resource content or prompt text.

## MCP explorer (15.8)

The explorer lets whoever can use the console connect to an MCP connection's server, using its stored secret, and call its tools for real. It goes through the same guarded client as team tools (the address rules above apply to every request, the notification stream included, which has its own per-event limit), and a tool the server does not say is read-only is refused without an explicit confirmation. That hint comes from the server, so it is a courtesy, not a protection: a server can call a write read-only. The server is untrusted: its names, descriptions, resources and prompts are shown as text, JSON or sanitised Markdown with no HTML, images or in-app links; its sampling, roots and elicitation requests are refused; the History is redacted of the connection's secret and never holds HTTP headers, stays in memory and goes with the session. Audit rows name the connection, host, prompt or tool and sizes, never a URI, arguments or an answer. Sessions are limited (idle, lifetime and count). As with the rest of the console there are no user accounts yet (see Known gaps), so anyone who reaches the API can use a workspace's connections.

## Sealed golden cases (17.3)

A sealed case exists so that a workflow is not written to fit it. What it expects is never in an agent's instructions, input, tools or workspace, in a run's events, in a log or in an audit entry, and no API response shows it: a sealed case has its name, its result and a link to its run. Its repo, commit and input are in the run, as for any run. It does **not** protect from a person who can read the database, from someone who can edit the workflow and guess from the result, or from deleting the case, which is allowed, audited and listed in the publish dialog.


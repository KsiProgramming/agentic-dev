# Lethal trifecta check

Roadmap phase: 13.9
Branch: plan/13.9-lethal-trifecta-check

## Context

An agent becomes an exfiltration risk when one flow gives it three things: it **reads private data**, it **reads untrusted input** that can carry instructions, and its output **can be sent out** of the run. This is Simon Willison's "lethal trifecta". Today the platform keeps the third leg away from agents by rule. Every outward write (`OUTWARD_WRITE_TOOLS`: `github.openPR`, `github.createRepo`, `jira.comment`, `jira.transition`) and `build.*` can only be called by a tool node (`tool_node_only`, `*_not_tool_node`), and each outward write needs a gate (`publish_without_gate`, `jira_write_without_gate`). The model behind these checks is not written down, though. Each new tool writes its own check by hand. Neither validation nor the canvas says why a flow is risky.

13.9 writes the model down once, per tool:
- **A tool manifest** declares each platform tool's legs.
- **One flow-level check** reads those legs and flags an outward step that an agent's data can reach without a gate in between.
- The canvas shows the issue on the node, and the side panel shows the legs of the tools a node is granted.

Later tools inherit the check by declaring their legs: user tools (15.4, whose row already says "every tool declares its trifecta legs"), GitHub issue tools (18.2) and plugin tools (10.1).

The check has to follow the data, not look at one node. Agents cannot hold an outward tool today, so a node holding all three legs never happens. The Done-when flow is an agent that reads issues and the repo, followed by a `jira.comment` tool node whose body is that agent's artifact.

It builds on:
- **5.3 / 5.4 node manifests and the side panel.** Tools are granted through the manifest, and the web keeps no list of kinds or tools.
- **5.6 live validation.** Issues show on their card and at the top of the side panel. The server is the only validator for everything except ports.
- **6.5 subflows.** Validation runs on the expanded tree, so a subflow's tools count as the caller's.
- **13.8 dry run.** The gate the check asks for already shows exactly what will go out.

What drives the design:
- **Principle 5 (repo, Jira and web content are data, never instructions).** Repo and Jira content are untrusted, whoever owns them.
- **Principle 2 (safe by construction).** The engine works out the legs from the tools. A workflow cannot declare its own legs away.
- **Principle 3 (humans approve irreversible actions).** The fix for a flagged flow is a gate before the outward step, after the last step that added a leg.
- **Tech-stack decision "`build.restore` is for tool nodes only (13.2)"**, which was taken partly "to keep 13.9's lethal-trifecta check simple".

## Scope

### In scope

- **Tool manifests** (`agentic_engine.tool_manifests.TOOL_MANIFESTS`). There is one per `PLATFORM_TOOL`, and a test fails when a tool has none. A manifest has `name`, `description`, `reads_private`, `reads_untrusted`, `sends_out` and an optional `exempt` (why an outward route does not count, shown as text). Legs of today's tools:

  | Tools | Private | Untrusted | Sends out |
  |---|---|---|---|
  | `repo.list_files`, `read_file`, `search`, `list_modules`, `diff` | yes | yes | no |
  | `scan.lint`, `scan.secrets`, `scan.dependencies` | yes | yes | no |
  | `jira.getIssue`, `jira.search` | yes | yes | no |
  | `jira.listTransitions` | yes | no | no |
  | `artifacts.list`, `artifacts.read`, `repo.write_file`, `repo.commit`, `repo.commitArtifacts` | no | no | no |
  | `github.openPR`, `github.createRepo`, `jira.comment`, `jira.transition` | no | no | yes |
  | `build.restore`, `build.test` | yes | yes | yes, exempt: "package registries on an allowlist, through the egress proxy; arguments fixed by the workflow" |

  Run artifacts and in-sandbox writes add no leg of their own. The data they carry is already counted at the step that read it (see the check below).
- **The run's context counts too.** A workflow whose `input.kind` is `jira_issue` gives every agent the issue brief (7.4), so it adds the untrusted and private legs. A `spec_file` input from the repo counts as a repo read.
- **The check** (`trifecta_issues`, in `structure_issues`, so it runs in `POST /workflows/{id}/validate`, on save and on `POST /runs`):
  - For each node that calls a tool with `sends_out` and no `exempt`, add up the legs of every node that runs before it in run order, including tool nodes, the hub's tools and review agents, plus the run's context.
  - The node is flagged `lethal_trifecta` when those legs include private and untrusted, at least one model-driven node ran before it, and no gate in its scope sits after the last node that added a leg. A fully deterministic flow has no model to steer, so it is never flagged.
  - The gate scope rule is the existing one: a gate on another route of a router does not count.
  - The message names the tools behind each leg and their nodes, for example: `node 'post': jira.comment sends data out after jira.getIssue ('spec_writer') read untrusted input and repo.read_file ('spec_writer') read private data; put a gate after 'spec_writer' and before 'post'`.
  - A future agent that holds all three legs in its own tools is flagged on itself with the same code.
- **The existing checks stay.** `publish_without_gate`, `jira_write_without_gate` and the `*_not_tool_node` checks keep their codes, and the trifecta issue appears beside them. It is the general rule that new tools inherit.
- **API.** `NodeManifest` gains `tools: list[ToolManifest]`, the tools that kind may be granted (agent, tool and the orchestrator's hub). It is empty for other kinds. `GET /node-types` and `schemas/fixtures/node-types.json` carry it, and the OpenAPI client is regenerated.
- **Canvas.** The issue shows on its card and in the issues list through 5.6, with no new code. In the side panel, each tool in a node's tools field shows its legs as neutral outline badges ("Private data", "Untrusted input", "Sends out", plus "Exempt" with its reason in a tooltip). They are never coloured, because colour means status only. The legs are read from the manifest.
- **Specs.**
  - tech-stack gets a "Lethal trifecta (13.9)" bullet under the tool layer, `tools` in "Node manifests (API contract)" and decisions-log rows.
  - The roadmap row gets its plan link.
  - `CHANGELOG.md` gets an entry.

### Out of scope

- **Repo visibility.** The repo always counts as private. Validation does not know which repo a run will use, so dropping the leg for a public repo at `POST /runs` is not done here (left for later, not on the roadmap).
- **Flagging build egress.** Flagging `build.*` would mean a gate before every evidence pack (13.3), which changes SDD. It is declared and exempt, with a decisions-log row.
- **Jira-triggered runs of a workflow whose input is not `jira_issue`.** The trigger (7.3) is not in the spec. See the open questions.
- **Folding the per-tool gate checks into the trifecta rule.** Not done now. It would change issue codes that the canvas and tests already use.
- **Legs for user tools (15.4) and plugin tools (10.1).** Each of those phases declares its own legs.
- **A browser mirror of the check.** The server stays the validator (decision "Live validation (5.6)").

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the check looks | Data flow: the legs of every node that runs before an outward step | Agents cannot hold outward tools, so a check on one node alone never fires. Counting by run order is conservative and also covers branches, artifacts and input chains. |
| Repo and Jira reads | Both private and untrusted | Principle 5 treats repo and Jira content as data whoever owns them, and the repo is assumed private because validation does not know it. |
| Build egress | Declared as outward, exempt with a reason | The routes are allowlisted registries with arguments the workflow fixes, and flagging them would put a gate before every evidence pack. Recorded so 13.9 stays honest about the gap. |
| What clears the issue | A gate in the outward step's scope, after the last node that added a leg | A gate placed before the reads does not let anyone see what goes out. 13.8's plan mode shows the exact payload at that gate. |
| Deterministic flows | Never flagged | The trifecta needs a model to be steered. A flow with only tool nodes has none. |
| Existing gate checks | Kept, and the trifecta issue appears beside them | Issue codes do not change. The trifecta rule covers tools that have no hand-written check. |
| Where legs are served | `NodeManifest.tools` in `GET /node-types` | Tools are granted through the node manifest (tech-stack, tool layer), so the web keeps no tool list. |
| How legs look | Neutral outline badges in the side panel | Colour means status only (design rules). |
| Order of work | Engine, then API, then web | The engine owns the tools and the check, and the web only shows what the manifest says. |

## Open questions

- None. **Settled during the build:** a Jira trigger (7.3) can start a workflow whose `input.kind` is not `jira_issue`. Its agents still receive the issue brief, but validation does not count it. 13.9 records this as a known gap in tech-stack (Tool layer, "Lethal trifecta"): such a flow is still flagged when its agents read the repo, since a repo read carries both legs. Whether the trigger's configuration should check it is left to 7.3's owner.

## Found while building

- SDD with `checks` (13.4) puts its last gate, `approve_pr`, on a router's route inside `review_loop`, and `publish` is after the loop. The first version of the check flagged it, because that gate is not in `publish`'s scope. The loop's `until` reads `results.approve_pr.data.decision`, so the loop cannot end before the gate answered: a gate inside a loop body now counts for what follows the loop when the `until` reads its decision (`_exit_gate_at`, with a test). Every built-in template is tested to have no `lethal_trifecta` issue.

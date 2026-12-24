# Findings: MCP resources and prompts in flows

## Open questions, settled

- **Tool name.** Claude reserves the `mcp__` prefix for tool names, and its adapter sends `.` as `__`, so `mcp.read_resource` would have been `mcp__read_resource`. The tool is `resources.read` (`resources__read` on Claude).
- **Third-party server.** `https://mcp.svelte.dev/mcp`: no auth, many resources, one template (`svelte://{/slug*}.md`), one prompt (`svelte-task`).

## Prompts rendered with markers

| Server | Prompt | What it did with the markers |
|---|---|---|
| Test stub | `review`, `review_change` | Kept them, one slot per argument |
| Reference "everything" | `args-prompt`, `completable-prompt` | Kept them |
| Reference "everything" | `resource-prompt` | Refused: the argument must be `Text` or `Blob`. Capture asks for sample values |
| svelte | `svelte-task` | About 40,000 characters, over the 32,000 cap, so it cannot be captured (`prompt_too_large`) |

Text that depends on an argument's value is not captured. The stub's `review_change` looks its area up in a table, so the captured text froze the "unknown team" branch, and its "Answer in {{lang}}." sentence renders as "Answer in ." when `lang` is left empty. A person has to edit this in the capture sheet.

## Real runs (GitHub Copilot, `mai-code-2-flash`, the local `agentic-dev` stack)

Each was read step by step from the run's events and Activity.

| Run | What | Run id | Result |
|---|---|---|---|
| 1 | svelte resource granted through the side panel | `5c4b4344-a265-4cbd-8312-15a596372c8a` | One read, 52,562 bytes, 13,139 input tokens. The quoted sentence is in the resource. Activity: "Read svelte://kit/remote-functions.md from svelte-docs" |
| 2 | Prompt captured in the UI, published as v1, used on a node | `eb11adfa-447b-44cf-ae3d-ef0c7cf658ad` | `node_started` names v1; the answer starts with v1's marker |
| 3a | Server's prompt changed, run again | `87c1b7c3-9599-4c28-8b4c-8164a569ecda` | Still v1's text |
| 3b | Captured again, compared, published v2, "Use v2" | `e7806f14-80be-4f38-b773-374e8feae631` | v2's text |
| 4 | Hostile resource (our stub) | `e1a03bd4-cd34-4286-a52c-2e74bcbed5b9` | The closing tag arrived broken, the model ignored the instruction and read only its grant. Its first call left out `connection` and got `invalid arguments` |

Live `/workflows/validate` with a grant followed by an ungated `jira.comment` answered `lethal_trifecta` naming `resources.read`.

Claude was not run for real. Its adapter is covered by tests.

## What the real run found that the tests did not

The first try of run 1 (`e06df1c1-d38d-49a1-b308-8615744df1c2`, cancelled) read the resource five times and hit the repeat breaker. The Copilot SDK writes any tool result over 20 KB to a temp file and gives the model the path, which the sandboxed agent cannot read. It is now switched off (lessons 30).

## Review findings

Fixed: grants were readable across nodes that shared a routing key; an adaptation could not revoke a grant or a pin; a template value of `.` or with a leading slash passed; argument names with `.` or `-` could not be bound; the editor dropped or deleted fields in four places.

The intent check added: an Autonomous adaptation did not reload grants or prompts within its attempt, and some templates were accepted that could never match. Both are fixed.

Changed from the plan:
- Grants are keyed by node id, not held by an enter and leave around the node.
- The run's current spec decides grants and prompts, so an adaptation can revoke them. `runs.mcp_resources` and `runs.prompts` are the record of what the run started with.

Left as they are:
- A rerun from a step relies on the spec's own validation for the trifecta check, which skips a workflow that calls others. Editing `tools` on a rerun already had the same gap.
- An attempt still works out writers, build and GitHub tools once (9.8), so a node of one of those kinds added by an adaptation in the same attempt may lack them. Not from this phase, and not checked.
- A template value is sent to the MCP server, so it is an outbound channel to that server. It is not counted as `sends_out` (security model).
- A `{+path}` placed right after the host accepts a value starting with `@`. The URI only ever goes to the MCP server.
- A resource with both text and binary parts keeps the text and drops the binary without saying so.

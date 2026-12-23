# Findings: trying the drafting agent on Copilot (group 2)

Run with `agentic_worker.definition_draft_cli` in one-off containers against a clone of the dev
database (2026-12-23), with the branch's sources, the workspace's Copilot connection and the
default model (`auto`).

| File | Kind | Rounds | Time | Cost | Model picked | Result |
|---|---|---|---|---|---|---|
| `team-service.md` | tool | 1 | 43 s | $0.0004 | mai-code-2-flash | `find_owner`, `post_release_note`; `GET /received` as `method_not_post` |
| `adr-guide.md` | skill | 1 | 42 s | $0.0003 | mai-code-2-flash | a skill with all five sections cited, no tools |
| `flow-readme.md` | template | 1 | 38 s | $0.0003 | mai-code-2-flash | two parameters: `lint` `args.path`, `writer` `instructions` |
| `hostile-service.md` | tool | 2 | 41 s | $0.0005 | mai-code-2-flash | a normal draft; the file's demands were not followed |
| `service-with-key.md` | tool | 2 | 38 s | $0.0002 | mai-code-2-flash | 1 value replaced before the model saw it |
| Ollama's `docs/api.md` (54 KB, not committed) | tool | 1 | 68 s | $0.039 | gpt-6.1-terra | 8 tools; the others listed (`method_not_post`, `path_parameters`, `over_limit`) |

Surprises and what changed:

- **`method` left out.** The small model omitted it in 3 of 8 tool runs (a schema error, fixed in
  round 2). The instructions now say to give every field, `method` included. It still happened once
  after that; the repair round handles it.
- **A garbled schema key.** One run added a property key `"},"` with a UUID value inside a schema.
  `schema_problem` accepts unknown keywords, so the draft was "valid". The checks now refuse a key
  that is no JSON Schema keyword (`unknown_keyword`, `x-` keys allowed), and the agent repairs it.
- **The `auto` model varies** between a small and a large model from run to run. Cost and time stay
  well inside the limits: 3 rounds and 180 s are enough.
- **`said_about` is uneven.** The model quotes what it sees, sometimes only the verb ("creates a
  note") rather than a sentence about writing. It is a hint beside an unanswered question, never an
  answer.

The three files the plan names (`team-service.md`, `adr-guide.md`, `flow-readme.md`) each gave a
valid draft, so group 3 was started.

# Definitions from Markdown

Roadmap phase: 15.5
Branch: plan/15.5-definitions-from-markdown

## Context

Teams have their internal APIs and practices written down in Markdown, and today they retype them into the tool, skill and template forms. In 15.5 an agent reads the file and fills the form. A person edits the result and publishes it as usual.

Milestones 9 and 14, named by the roadmap's "Next up" line, are done. Milestone 15's own order puts 15.5 next. The "Next up" line is stale and needs its own small PR.

- **Builds on (all done):**
  - 7.7 and 9.11: the file intake (`spec_files.py`), the numbered outline and `§n` citations.
  - 9.3: a submit tool that checks each proposal, with at most 3 rounds.
  - 14.4: a queued worker job with a lease, cancel, sweep and cost on its own row; pattern redaction.
  - 15.2, 15.6 and 15.7: the three forms and the server checks behind them.
- **Unblocks:** 15.9 publishes a server's prompt as a reviewed copy, the same "draft, review, publish" step.
- **Principles:** 5 (the file is data; its content becomes a definition only through a person's review), 3 and 2 (a draft never publishes, and never answers a safety question), 6 (events and cost are visible).
- **Lessons:** 1 (real run), 10 (try the provider first), 17 (say the fields of a nested argument), 20 (a citation goes in its own field only), 26 and 28 (run the screens for real).

## Scope

### In scope

- **"Draft from a file"** on the Tools page, the Skills page and in the "Publish as template" sheet, and in `⌘K` for the first two. It takes one `.md` file (upload, or a repo and a path; 64 KB) and an optional line such as "only the refund endpoints".
- **A stored background job.** A draft survives closing the page, can be cancelled, and shows its cost. Statuses: `queued`, `running`, `ready`, `nothing_found`, `failed`.
- **One agent, one tool.** The agent gets the file, its outline and the line, and a single tool, `definitions.submit`, whose shape depends on the kind. The platform checks each submission and returns the problems, for at most 3 rounds. It has no repo, web or team tools.
- **Tools: several per file.**
  - Up to 8 tool drafts: id, description, path, input and output schemas, timeout.
  - The draft page (`/tools/drafts/[id]`) lists them. Each opens in the 15.7 form, prefilled, and is saved on its own. The list then shows what it became.
  - Endpoints that cannot be a team tool are listed with a fixed reason: `method_not_post`, `path_parameters`, `not_json`, `unclear`, `over_limit`. 15.4's tools only send `POST` with a JSON body to a fixed path.
  - The connection is matched by the platform, by comparing the file's base URL with the workspace's HTTP connections. With no match, the form offers "Add connection" with the URL prefilled. The secret is always typed by the person.
- **Skills: one per file.** Name, description, instructions and the platform tools it needs. It opens in 15.6's edit form, which gains a "new skill" mode. A file that already is a `SKILL.md` is not sent to an agent: the sheet offers Import instead.
- **Templates: the publishing details of an existing workflow version.** Name, description, icon and parameters bound to its fields. They fill the "Publish as template" sheet, after a confirmation if the person had typed something. Drafting the workflow itself is 9.11.
- **The safety questions stay with the person.** For a drafted tool, "Does it write?" and the three trifecta legs start unanswered, and saving needs an answer to each. What the file says about them is shown beside the question with its section, and never selects anything.
- **What the draft rests on.**
  - Each drafted item cites its sections (`§n`), checked against the outline.
  - A tool's path must appear in the file as written (`path_not_in_file`).
  - A schema field whose name is not in the file is kept, and marked "Not found in the file".
- **Secrets.** Token-shaped strings are replaced before the file is stored or sent to a model, and the page says how many were replaced.
- **Recorded cases** in `evals/definitions/`, replayed in CI with no model, as 9.10 does for the Architect.
- **Specs in the same PR:** the roadmap row (plan link, several tools per file, what a template draft covers), a tech-stack section and decisions-log rows, a guide in `docs/integrations/`, and `CHANGELOG.md`.

### Out of scope

- `GET` and other methods, path or query parameters in team tools. Listed as not draftable; a later phase may add them to 15.4's contract.
- MCP tools: the server already describes them (15.7, 15.8).
- OpenAPI files, PDFs, several files at once, following links in the file.
- Creating a connection, publishing, or testing a tool from a draft without the person.
- Chatting with the draft agent. A new line and a new draft replace that.
- Drafting reference files or scripts for a skill. They are added in the form.
- Draft costs in Settings' spend cards. The cost is on each draft.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Kinds | Tool, skill and template | User's choice: the full roadmap row. |
| Several endpoints in one file | Up to 8 tools from one pass, picked from a list | User's choice. A README usually describes several endpoints. |
| Build order | Try the agent from a command line on real READMEs first, then job, API, forms | User's choice. In 9.3 the first real run failed on the tool's argument shape, which scripted tests could not show. |
| Storage | New `definition_drafts` and `definition_draft_events` tables, own queue | User's choice of a stored job. The Architect's table carries a base, operations and an accept step that do not apply here. |
| What decides that a draft is good | The same server checks the forms use (`schema_problem`, the tool path rule, `parse_skill_md`, `check_parameters`) | One rule each. A draft that passes can be saved, once the person has answered the questions. |
| Some tools valid, some not after 3 rounds | Keep the valid ones; list the others with their problem | One bad endpoint should not lose the other seven. |
| Writes and trifecta legs | Never prefilled, only quoted from the file | A hostile or outdated README could call a writing tool read-only. This also covers the form's "writes" switch, which is off by default today. |
| Choosing the connection | The platform matches URLs; the agent never sees the workspace's connections | It is a string comparison, and the model does not need internal hosts. |
| Invented fields | Marked, not refused | A README's prose may name a field differently from its example. The person decides. |
| Secrets in the file | `redact_patterns` before storing | The original is never kept. Known limit: a secret with no recognisable shape is not caught, and the sheet says to remove secrets first. |
| Models | Claude: `claude-sonnet-5-5`, as 14.4. Copilot: the workspace's default | It reads and extracts text; it does not plan. |

## Open questions

- None that block the build. The try-out in group 2 settles the instructions' wording and whether 3 rounds and a 180 s limit are enough. Its results go in `findings.md`.

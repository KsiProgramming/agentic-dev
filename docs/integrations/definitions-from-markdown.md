# Definitions from Markdown

Give the platform a Markdown file and an agent drafts a team tool, a skill, or the publishing
details of a template from it. You check the draft in the usual form and save it. A draft creates
nothing by itself.

## Start one

- **Tools** or **Skills** page: "Draft from a file" (also in `⌘K`).
- **Publish as template**, on a stored workflow: "Fill from a file".

Upload a `.md` file of at most 64 KB, or give its path in one of the workspace's repos. A line such
as "only the refund endpoints" narrows what is drafted. The draft runs on your default provider;
its cost and time are shown on the draft.

Values that look like tokens or keys are replaced before the file is stored or shown to a model.

## What makes a good file

- **A tool:** one `POST` endpoint with a JSON body and a fixed path. Write the base URL, the path,
  each field with its type and whether it is required, and the answer. Up to 8 tools come from one
  file. `GET` endpoints and paths with parameters are listed as not possible.
- **A skill:** a practice to follow (when to use it, the steps, the rules). A file that is already
  a `SKILL.md` is imported instead.
- **A template:** what the workflow does and what people change each time.

## Check the draft

- Answer "Does it write?" and the three questions about private data, untrusted content and sending
  data out. They are never filled in for you; what the file says is shown beside each.
- Look at fields marked "Not found in the file".
- A tool needs a connection to its host. The form offers to add one with the URL filled in; you
  type the secret.
- Test and publish as usual.

## API

`POST /definition-drafts`, `GET /definition-drafts` and `/{id}`, `/{id}/file`, `/{id}/events`,
`POST /{id}/cancel`. A save through `POST /tools`, `POST /skills` or
`POST /workflows/{id}/template` may carry `from_draft: {draft_id, item}`.

## Recorded cases

`uv run python -m agentic_worker.definition_eval replay --check` replays what a real model
submitted for the files in `evals/definitions/` against today's checks. `live --workspace <id>
--connection <id>` records them again on a real provider.

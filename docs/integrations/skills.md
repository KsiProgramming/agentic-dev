# Skills

A skill is know-how your team writes once and agents load when a task matches: how you write an architecture record, what your pull requests must contain, which checks a module needs. An agent is told each attached skill's name and description, and loads the body only when it needs it.

## Write one

A skill is a `SKILL.md`, alone or in a folder with the files it points to:

```text
module-brief/
  SKILL.md
  references/template.md
```

```markdown
---
name: module-brief
description: How this team writes a brief of a module. Use when asked for a brief.
---

Read `references/template.md` and fill every section.
```

`name` is the skill's id (lowercase letters, digits and hyphens, at most 64). `description` is what the agent reads to decide whether to load it, so say when to use it. Files are UTF-8 text: at most 50, 256 KB each and 2 MB together. Scripts are stored and copied for agents to read; they are never run.

You can also start from a Markdown file: see [Definitions from Markdown](definitions-from-markdown.md).

## Import, publish, edit

1. Open **Skills** and choose **Import skill**: one `SKILL.md`, or the folder that holds it. Tick the tools the skill needs (a `SKILL.md` does not say them).
2. Read it, then **Publish**. There is no unpublish, and once a skill has a published version its drafts cannot be attached.
3. To change it, use **Edit as new version** or **Import new version**. Versions never change. **Compare** shows what differs from the published one, and **Used by** shows the workflows that attach it.

## Attach it to an agent

In the builder, open an agent step and tick the skill under **Skills** (at most 8). The step pins that version. A skill never grants a tool: when the step lacks one it needs, **Grant N tools** adds it, and you decide. When a newer version is published, the step keeps its pin and offers **Use vN**. A run pins its versions when it starts, so publishing never changes a run in flight.

## See what an agent used

A run's Activity names the skills each step was given, "not loaded" for one the agent never opened, and each load and file read with its version.

A skill's text is instructions to the agent, below the step's own instructions and the workspace rules. Only attach skills written by people you trust to instruct your agents.

## API

`POST /skills`, `POST /skills/{id}/versions`, `POST /skills/{id}/publish`, `GET /skills`, `GET /skills/{id}/versions`, `GET /skills/{id}/used-by`, all under `?workspace_id=`. The contract is in `specs/tech-stack.md` → "Skills (15.3, API contract)".

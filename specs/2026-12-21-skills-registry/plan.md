# Plan: Skills

Contract first, then backend (store, API, engine, runtime, Architect), then the real run. This phase has no UI work beyond the generated client and `EVENT_TYPES`; the screens are 15.6. Each group leaves `main` working.

## 1. Contract and spec models

- [x] `specs/tech-stack.md`:
  - a "Skills (15.3, API contract)" section covering the format and caps, tables, API, validation issues, prompt section and framing, `skills.*` tools, events, sandbox path, trifecta legs and `architect.list_skills`;
  - one line in "What an agent is told" for the "# Skills" section's place;
  - a line under Tool layer;
  - decisions-log rows for the decisions in `requirements.md`.
- [x] `specs/roadmap.md`:
  - 15.3's row gets its "Plan:" link;
  - check the 15.6 row added on the planning branch.
- [x] `CHANGELOG.md` entry under `## [Unreleased]`.
- [x] `agentic_engine.spec.models`: `SkillRef {id, version}` and `AgentNode.skills: list[SkillRef]`, at most 8 and unique. The skill id pattern is shared with the parser.
- [x] Node manifest for `agent`:
  - `skills` under advanced, with `ui:field: json`;
  - `default` unchanged.
- [x] `scripts/export_workflow_schema.py`: regenerate the JSON Schema, `node-types.json` and the architect fixtures. The stale-fixture tests must pass.
- [x] The pure skill model and parser in `agentic_runtime.skills`, shared by the store, the API and the tools:
  - `parse_skill_md` (frontmatter and body), the caps (`SKILL_BODY_CAP`, `SKILL_FILES_MAX`, file and total sizes) and path normalisation;
  - fixed refusal codes: `skill_md_invalid`, `skill_name_invalid`, `skill_description_missing`, `skill_too_large`, `skill_path_invalid`, `skill_file_not_text`;
  - frontmatter parsed with `yaml.safe_load`, mappings only.

## 2. Store and migration

- [x] Alembic `0062_skills` creates:
  - `skills` (workspace, `skill_id`, `created_at`, `latest_version`);
  - `skill_versions`: workspace, skill, version, `name`, `description`, `body`, `files` as JSONB `[{path, content, size, sha256}]`, `tools`, `created_at`. It is append-only (a trigger refuses `UPDATE` and `DELETE`, as in `0024`).
  - `skill_publications` (append-only, as in `0027`);
  - `runs.skills` (JSONB, nullable).
- [x] `agentic_store.skills`:
  - `create_skill`, `add_version`, `publish_version`, `list_skills`, `get_skill` and `list_versions`;
  - `read_file`;
  - `load_skills(refs)`, which returns the catalogue a sync check needs (versions, drafts, tools);
  - `latest_published(workspace)` for the Architect.
  - Every call takes the workspace.

## 3. API

- [x] `packages/api` routes:
  - `POST /skills {skill_md, files?, tools?}` returns `201` with version 1. Errors: `409 skill_exists`; `422` with the parser's code, or `unknown_tool` for a tool outside `AGENT_TOOLS`.
  - `POST /skills/{id}/versions` takes the same body and returns `201` with the next version. The frontmatter `name` must equal the id (`422 skill_name_mismatch`).
  - `POST /skills/{id}/publish {version}` returns `200`, or `409 already_published`.
  - `GET /skills` returns `{items: [{skill_id, name, description, latest_version, published_version, updated_at}]}`.
  - `GET /skills/{id}?version=` returns the version with its body, the file list without content, the tools and `published_at`.
  - `GET /skills/{id}/versions`.
  - `GET /skills/{id}/files/{path}?version=` returns the file as text, with `X-Content-Type-Options: nosniff`.
  - Any other workspace's skill, version or file is `404`.
- [x] Audit: `skill.created`, `skill.versioned` and `skill.published`, with ids, version, file count and sizes, never content.
- [x] Regenerate OpenAPI and the web's generated client. This is generated code only.

## 4. Engine: validation and pinning

- [x] `validate_workflow(..., skills=catalogue)` adds the issues on `<path>.skills[i]`:
  - `unknown_skill`;
  - `skill_unpublished`;
  - `duplicate_skill`;
  - `skill_tool_not_granted`, whose message names the tool and the skill.
  Skills in expanded subflows and composites are checked too. The call sites (`POST /workflows/{id}/validate`, save, `POST /runs`, canvas live validation, `check_ops`) load the catalogue through `load_skills`.
- [x] `create_run` resolves and stores `runs.skills` (node key to `[{id, version}]`). A resume and a rerun from a step keep it. A rerun from the beginning resolves again from the spec, which is the same pins.
- [x] `agentic_engine.tool_manifests` adds `skills.load` and `skills.read_file` as private-only manifests:
  - they go into `SKILL_TOOLS`, outside `AGENT_TOOLS` and the palette;
  - a spec that grants one by hand gets `unknown_tool`;
  - the registry test is updated.
- [x] Trifecta: the check counts the skills tools' leg on a node with skills. A test covers a node whose only private leg comes from a skill.

## 5. Runtime and worker

- [x] `AgentRequest.skills` (the index: name, version, description). The prompt builder adds "# Skills" after "# Workspace rules", with fixed framing text written from the stored versions, never from model output.
- [x] The engine adds `skills.load` and `skills.read_file` to the tools of an agent node with skills. It sets a `NodeSkills` object per step (the `ReadableWriters` pattern), so the server serves only that node's pins. A map item, a loop pass and an orchestrator task take their node's pins.
- [x] `agentic_tools.skills` adds `build_skills_server(reader, node_skills)` and `open_skill_tools`:
  - a load answer is the framing, the body (capped) and the file list;
  - `read_file` returns one file (capped), or the fixed refusal texts `no skill 'x' is attached to this step` and `skill 'x' has no file 'p'`;
  - every tool goes through `strict_tool`, and its description says when to use it (lessons 16).
- [x] Event `skill_loaded` (`skill`, `version`, `path`, `chars`, `cut`, `call_id`) and `node_started.skills`. Add `skill_loaded` to `events.py` and to the web's `EVENT_TYPES` (lessons 21).
- [x] The worker copies the pinned versions to `/workspace/skills/<name>/v<version>/`. The copy is read-only and owned by root, mode 0444 for files. It happens on each attempt, like `artifacts_dir`. A copy that fails is logged, not fatal.
- [x] Copilot runtime: make sure the SDK's own skill discovery is off, with a test in `test_copilot_sdk` next to 15.1's flags. The Claude adapter is unchanged: it sends the prompt and our tools.

## 6. Architect

- [x] `architect.list_skills {}` on the `architect` server:
  - it is added to `ARCHITECT_TOOLS`, `ARCHITECT_MANIFESTS` and `DRAFT_TOOLS`;
  - its answer is `{skills: [{skill_id, version, name, description, tools}]}`, capped like the other answers;
  - a fixture `list-skills.json` holds an example answer.
- [x] `ARCHITECT_INSTRUCTIONS` and `OPS_REFERENCE` explain how to attach skills:
  - attach a listed skill with `skills: [{id, version}]` when its description matches a node's job;
  - grant the tools it needs.
  A test pins the wording.
- [x] `check_ops` passes the skill catalogue, so a draft that attaches an unknown skill fails a round with `unknown_skill`.

## 7. Real run and wrap-up

- [x] Real Copilot run A/B/C. One read-only agent node runs three times on a real repo: first with no skill, then with skill v1, then with v2 pinned. Read each run step by step in the console's Activity tab (see `validation.md`).
- [x] If the run shows something the tests did not, add an entry to `specs/lessons.md` (what happened, the rule, what enforces it).
- [ ] Bring the tech-stack section up to date with what was built (done); open the PR with the `open-pr` skill.

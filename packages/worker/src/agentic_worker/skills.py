"""The skills of a run (15.3): the versions its agent nodes are pinned to, read once when an attempt
starts, and their read-only copy in the sandbox.

`runs.skills` holds the pins (node id to `[{id, version}]`), taken from the spec when the run was
created; a node an adaptation added later is pinned by its own spec. The versions are append-only
and nothing deletes them, so a resume, a rerun from a step and a run that waited a week at a gate
all tell the same text. Copying into the sandbox is never required: a copy that fails is logged and
the run goes on, since `skills.load` reads the stored versions, not the copy.
"""

import logging
from collections.abc import Mapping

from pydantic import JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agentic_engine.spec import skill_pins
from agentic_runtime.skills import SKILL_MD, PinnedSkills, SkillRef, SkillVersionData
from agentic_sandbox import Sandbox, SandboxError
from agentic_store import SkillVersionNotFoundError, StoredRun, load_versions
from agentic_worker.errors import RunSetupError

log = logging.getLogger(__name__)


def run_pins(run: StoredRun) -> dict[str, list[SkillRef]]:
    """Each agent node's pinned skills: the run's stored pins, and the spec's for a node they do
    not name (one an adaptation added)."""
    spec_pins = skill_pins(run.spec.root)
    merged: dict[str, list[dict[str, JsonValue]]] = {**spec_pins, **(run.skills or {})}
    found: dict[str, list[SkillRef]] = {}
    for node_id, refs in merged.items():
        try:
            found[node_id] = [SkillRef.model_validate(ref) for ref in refs]
        except ValidationError:
            raise RunSetupError(f"the pinned skills of {node_id!r} are not readable") from None
    return found


async def load_pins(
    sessions: async_sessionmaker[AsyncSession], run: StoredRun
) -> PinnedSkills | None:
    """The `PinnedSkills` of `run`, or `None` when no node has a skill. Raises `RunSetupError` when
    a pinned version is not stored."""
    by_node = run_pins(run)
    refs = [(r.id, r.version) for node_refs in by_node.values() for r in node_refs]
    if not refs:
        return None
    try:
        versions = await load_versions(sessions, run.workspace_id, refs)
    except SkillVersionNotFoundError as e:
        raise RunSetupError(str(e)) from None
    return PinnedSkills(by_node, versions)


def skill_md(skill: SkillVersionData) -> str:
    """The `SKILL.md` a version is copied as: its frontmatter and body."""
    return (
        f"---\nname: {skill.name}\ndescription: {_quoted(skill.description)}\n---\n\n{skill.body}\n"
    )


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


async def copy_skills(sandbox: Sandbox, pins: PinnedSkills) -> None:
    """Copy every pinned version read-only to `/workspace/skills/<name>/v<version>/`, scripts
    included (stored and copied, never run). A copy that fails is logged, not raised."""
    for skill in pins.versions():
        files: Mapping[str, bytes] = {
            SKILL_MD: skill_md(skill).encode(),
            **{f.path: f.content.encode() for f in skill.files},
        }
        try:
            await sandbox.put_skill(skill.name, skill.version, files)
        except (SandboxError, ValueError, OSError) as e:
            log.warning(
                "skill %s v%d was not copied into the sandbox: %s", skill.name, skill.version, e
            )


__all__ = ["copy_skills", "load_pins", "run_pins", "skill_md"]

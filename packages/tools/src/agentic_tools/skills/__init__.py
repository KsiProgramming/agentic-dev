"""The `skills.*` tools (15.3): `skills.load` and `skills.read_file`, which serve an agent the
skills its node is pinned to, and nothing else.

A tool call carries the node id the agent's calls go out as, so one `SkillTools` serves every agent
of a run: it asks the run's `PinnedSkills` which versions that key has (the engine tells it when an
agent starts and ends). A call for a skill the step is not pinned to is one fixed refusal, never
another skill's text. What the tools return is what a person on the team wrote and published:
instructions below the agent's own and the workspace rules, framed as such (`load_answer`). Every
call is reported (`skill_loaded`) with sizes only, never the text.
"""

from collections.abc import Sequence
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from agentic_runtime.skills import (
    CUT_NOTE,
    LOAD_TOOL,
    MAX_ANSWER_CHARS,
    NO_FILE,
    NOT_ATTACHED,
    READ_FILE_TOOL,
    READ_FRAMING,
    SKILL_ID_PATTERN,
    SKILL_MD,
    PinnedSkills,
    SkillError,
    SkillVersionData,
    load_answer,
    normalise_skill_path,
)
from agentic_runtime.tools import ToolDefinition, ToolOutput

INTENT_MAX_LENGTH: Final = 80
_INTENT = "Why you make this call, in under 10 words. Shown to the people following the run."

LOAD_DESCRIPTION: Final = (
    "Load one of the skills listed under '# Skills' in your instructions: returns its body, "
    "which you follow for this task, and the files it holds. Call it before you start when the "
    "skill's description matches your task."
)
READ_FILE_DESCRIPTION: Final = (
    "Read one file of a skill you loaded (a reference, a template), by the path `skills.load` "
    "listed. Use it when the skill's body tells you to, or when you need the file."
)


class _LoadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str, Field(pattern=SKILL_ID_PATTERN, description="A skill's name, from '# Skills'.")
    ]
    description: Annotated[
        str | None, Field(default=None, max_length=INTENT_MAX_LENGTH, description=_INTENT)
    ] = None


class _ReadFileArgs(_LoadArgs):
    path: Annotated[
        str, Field(min_length=1, max_length=256, description="A file path `skills.load` listed.")
    ]


def _schema(model: type[BaseModel], example: dict[str, JsonValue]) -> dict[str, JsonValue]:
    schema: dict[str, JsonValue] = model.model_json_schema()
    schema["additionalProperties"] = False
    schema["examples"] = [example]
    return schema


class SkillTools:
    """A `ToolExecutor` for `skills.load` and `skills.read_file` over a run's `PinnedSkills`."""

    def __init__(self, pins: PinnedSkills) -> None:
        self._pins = pins
        self._definitions = (
            ToolDefinition(
                name=LOAD_TOOL,
                description=LOAD_DESCRIPTION,
                input_schema=_schema(
                    _LoadArgs, {"name": "module-brief", "description": "Load the brief skill"}
                ),
            ),
            ToolDefinition(
                name=READ_FILE_TOOL,
                description=READ_FILE_DESCRIPTION,
                input_schema=_schema(
                    _ReadFileArgs,
                    {
                        "name": "module-brief",
                        "path": "references/template.md",
                        "description": "Read the brief template",
                    },
                ),
            ),
        )

    def definitions(self) -> Sequence[ToolDefinition]:
        return self._definitions

    async def call(
        self, name: str, arguments: dict[str, JsonValue], *, node_id: str | None = None
    ) -> ToolOutput:
        try:
            if name == LOAD_TOOL:
                load = _LoadArgs.model_validate(arguments)
                return await self._load(node_id, load.name, name, arguments)
            if name == READ_FILE_TOOL:
                read = _ReadFileArgs.model_validate(arguments)
                return await self._read(node_id, read.name, read.path, name, arguments)
        except ValidationError as e:
            fields = ", ".join(str(err["loc"][0]) for err in e.errors() if err["loc"])
            return ToolOutput(text=f"invalid arguments: {fields}", is_error=True)
        return ToolOutput(text=f"unknown tool: {name}", is_error=True)

    def _skill(self, key: str | None, name: str) -> SkillVersionData | None:
        return self._pins.attached(key, name)

    async def _load(
        self, key: str | None, name: str, tool: str, arguments: dict[str, JsonValue]
    ) -> ToolOutput:
        skill = self._skill(key, name)
        if skill is None or key is None:
            return ToolOutput(text=NOT_ATTACHED.format(name=name), is_error=True)
        text, chars, cut = load_answer(skill)
        await self._pins.loaded(
            key,
            tool,
            arguments,
            {
                "skill": skill.name,
                "version": skill.version,
                "path": SKILL_MD,
                "chars": chars,
                "cut": cut,
            },
        )
        return ToolOutput(text=text)

    async def _read(
        self, key: str | None, name: str, path: str, tool: str, arguments: dict[str, JsonValue]
    ) -> ToolOutput:
        skill = self._skill(key, name)
        if skill is None or key is None:
            return ToolOutput(text=NOT_ATTACHED.format(name=name), is_error=True)
        try:
            file = skill.file(normalise_skill_path(path))
        except SkillError:
            file = None
        if file is None:
            return ToolOutput(text=NO_FILE.format(name=name, path=path[:200]), is_error=True)
        text, cut = file.content, False
        if len(text) > MAX_ANSWER_CHARS:
            text, cut = text[:MAX_ANSWER_CHARS] + CUT_NOTE.format(cap=MAX_ANSWER_CHARS), True
        await self._pins.loaded(
            key,
            tool,
            arguments,
            {
                "skill": skill.name,
                "version": skill.version,
                "path": file.path,
                "chars": len(file.content),
                "cut": cut,
            },
        )
        head = READ_FRAMING.format(path=file.path, name=skill.name, version=skill.version)
        return ToolOutput(text=f"{head}\n\n{text}")


def open_skill_tools(pins: PinnedSkills) -> SkillTools:
    """The skill tools of one run, over what its nodes are pinned to."""
    return SkillTools(pins)


__all__ = ["SkillTools", "open_skill_tools"]

"""Team prompts (15.9): frozen copies of an MCP server's prompts, reviewed by a person.

A version holds the text, with `{{argument}}` slots, its arguments and where it came from. A node
takes its instructions from one version (`PromptRef`): the engine fills the slots in one pass, so
a slot inside a value stays as it is. Nothing here calls a server.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

PROMPT_ID_PATTERN: Final = r"^[a-z0-9][a-z0-9-]{0,63}$"
"""Lowercase letters, digits and hyphens, as a skill's id."""

ARGUMENT_NAME_PATTERN: Final = r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$"
PROMPT_TEXT_CAP: Final = 32_000
"""The most characters of a version's text."""
MAX_ARGUMENTS: Final = 20
ARGUMENT_VALUE_MAX: Final = 4_000
DESCRIPTION_MAX: Final = 1_024
MAX_VERSION: Final = 2_147_483_647

PromptId = Annotated[str, Field(pattern=PROMPT_ID_PATTERN)]


class PromptArgument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=ARGUMENT_NAME_PATTERN)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    required: bool = False


class PromptSource(BaseModel):
    """Where a version was captured: the connection, the prompt's name on the server and when."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connection: str = Field(min_length=1, max_length=48)
    prompt: str = Field(min_length=1, max_length=256)
    captured_at: datetime


class PromptRef(BaseModel):
    """The version a node takes its instructions from, and the values of its arguments."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt: PromptId = Field(description="The team prompt's id.")
    version: int = Field(ge=1, le=MAX_VERSION, description="The version the node is pinned to.")
    arguments: dict[str, Annotated[str, Field(max_length=ARGUMENT_VALUE_MAX)]] = Field(
        default_factory=dict[str, str],
        max_length=MAX_ARGUMENTS,
        description="A value for each argument the version declares, written by the workflow's "
        "author or bound by a template's parameters; never an earlier step's output.",
    )


class PromptVersionData(BaseModel):
    """One stored version, as the engine reads it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt_id: PromptId
    version: int
    text: str
    arguments: tuple[PromptArgument, ...] = ()

    @model_validator(mode="after")
    def _unique(self) -> Self:
        names = [a.name for a in self.arguments]
        if len(names) != len(set(names)):
            raise ValueError("argument names must be unique")
        return self


def slot(name: str) -> str:
    return "{{" + name + "}}"


def fill(text: str, declared: Iterable[str], values: Mapping[str, str]) -> str:
    """`text` with each declared argument's slot replaced by its value (empty when none is given),
    in one pass: a slot inside a value is left as it is, and `{{x}}` that names no declared
    argument is ordinary text."""
    names = sorted(set(declared), key=len, reverse=True)
    if not names:
        return text
    pattern = re.compile("|".join(re.escape(slot(n)) for n in names))
    return pattern.sub(lambda m: values.get(m.group(0)[2:-2], ""), text)


class PinnedPrompts:
    """The team prompts a run's agent nodes take their instructions from, read once when the run
    starts."""

    def __init__(
        self,
        by_node: Mapping[str, PromptRef] | None = None,
        versions: Iterable[PromptVersionData] = (),
    ) -> None:
        self._versions = {(v.prompt_id, v.version): v for v in versions}
        self._by_node = dict(by_node or {})
        for ref in self._by_node.values():
            if (ref.prompt, ref.version) not in self._versions:
                raise ValueError(f"prompt {ref.prompt!r} version {ref.version} was not loaded")

    def __bool__(self) -> bool:
        return bool(self._by_node)

    def ref(self, node_id: str) -> PromptRef | None:
        return self._by_node.get(node_id)

    def instructions(self, node_id: str) -> str | None:
        """The filled text `node_id`'s agent is instructed with; `None` for a node that takes no
        prompt."""
        ref = self._by_node.get(node_id)
        if ref is None:
            return None
        version = self._versions[(ref.prompt, ref.version)]
        return fill(version.text, [a.name for a in version.arguments], ref.arguments)


def argument_names(arguments: Sequence[PromptArgument]) -> list[str]:
    return [a.name for a in arguments]

"""Request and response models of the skills API (15.3)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentic_api.definitions.from_draft import FromDraftIn
from agentic_runtime.skills import (
    FRONTMATTER_CAP,
    MAX_VERSION,
    SKILL_BODY_CAP,
    SKILL_FILE_CAP,
    SKILL_FILES_MAX,
    SKILL_ID_PATTERN,
    SKILL_PATH_CAP,
)


class SkillFileIn(BaseModel):
    """A text file that comes with a skill, at a relative path."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        max_length=SKILL_PATH_CAP,
        description="A relative path, such as `references/adr-template.md`. `..`, absolute "
        "paths, backslashes, `.git` and `SKILL.md` itself are refused.",
    )
    content: str = Field(max_length=SKILL_FILE_CAP, description="The file's text (UTF-8).")


class ImportSkillRequest(BaseModel):
    """A `SKILL.md` and its files, as `POST /skills` and `POST /skills/{id}/versions` take them."""

    model_config = ConfigDict(extra="forbid")

    skill_md: str = Field(
        max_length=SKILL_BODY_CAP + FRONTMATTER_CAP,
        description="The `SKILL.md`: YAML frontmatter with a `name` (the skill's id) and a "
        "`description`, then the Markdown body.",
    )
    files: list[SkillFileIn] = Field(
        default_factory=lambda: list[SkillFileIn](),
        max_length=SKILL_FILES_MAX,
        description="Text files at relative paths, at most 50.",
    )
    tools: list[str] = Field(
        default_factory=list,
        max_length=64,
        description="The platform tools the skill needs, such as `repo.read_file`. A node that "
        "attaches the skill must grant them itself; a skill never grants a tool.",
    )
    from_draft: FromDraftIn | None = Field(
        default=None,
        description="The drafted skill this saves (15.5): marked saved in the same transaction.",
    )


class PublishSkillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, le=MAX_VERSION, description="The version to publish.")


class SkillErrorDetail(BaseModel):
    """The `detail` of a refused import or publish. `code` is the parser's (`skill_md_invalid`,
    `skill_name_invalid`, `skill_description_missing`, `skill_too_large`, `skill_path_invalid`,
    `skill_file_not_text`), or `unknown_tool` (a tool outside the platform's), `skill_name_mismatch`
    (a new version's `name` is not the skill's id), `skill_exists` or `already_published`."""

    code: Literal[
        "skill_md_invalid",
        "skill_name_invalid",
        "skill_description_missing",
        "skill_too_large",
        "skill_path_invalid",
        "skill_file_not_text",
        "unknown_tool",
        "skill_name_mismatch",
        "skill_exists",
        "already_published",
    ]
    message: str
    skill_id: str | None = Field(
        default=None,
        description="With `skill_exists`, the id of the skill that has the name, so a client can "
        "offer the import as its next version without reading the `SKILL.md` itself.",
    )


class SkillFileOut(BaseModel):
    """A file of a skill version, without its content (`GET /skills/{id}/files/{path}`)."""

    path: str
    size: int = Field(description="Bytes, as UTF-8.")
    sha256: str


class SkillVersionResponse(BaseModel):
    """One version of a skill."""

    skill_id: str = Field(pattern=SKILL_ID_PATTERN)
    version: int
    name: str
    description: str
    body: str
    files: list[SkillFileOut]
    tools: list[str]
    created_at: datetime
    published_at: datetime | None = Field(
        description="When this version was published; null for a draft."
    )


class SkillVersionsResponse(BaseModel):
    items: list[SkillVersionResponse] = Field(description="Newest first.")


class PublishedSkillOut(BaseModel):
    """What a skill's highest published version says: what a node that attaches it pins."""

    version: int
    description: str
    tools: list[str]


class SkillSummaryOut(BaseModel):
    """A skill in the workspace's list."""

    skill_id: str
    name: str
    description: str
    latest_version: int
    files: int = Field(description="How many files the latest version has, besides `SKILL.md`.")
    published_version: int | None = Field(
        description="The highest published version; null while none is."
    )
    published: PublishedSkillOut | None = Field(
        description="The highest published version's description and tools; null while none is. "
        "The fields above describe the latest version, which may be a draft."
    )
    updated_at: datetime = Field(description="When the latest version was imported.")


class SkillsResponse(BaseModel):
    items: list[SkillSummaryOut] = Field(description="By id.")


class SkillUseNodeOut(BaseModel):
    node_id: str
    version: int = Field(description="The version the node pins.")


class SkillUseOut(BaseModel):
    """A workflow whose latest version attaches the skill."""

    workflow_id: str
    name: str
    latest_version: int
    nodes: list[SkillUseNodeOut]


class SkillUsesResponse(BaseModel):
    items: list[SkillUseOut] = Field(
        description="By name. Only each workflow's latest version is counted."
    )

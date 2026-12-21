"""Request and response models of the skills API (15.3)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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


class SkillSummaryOut(BaseModel):
    """A skill in the workspace's list."""

    skill_id: str
    name: str
    description: str
    latest_version: int
    published_version: int | None = Field(
        description="The highest published version; null while none is."
    )
    updated_at: datetime = Field(description="When the latest version was imported.")


class SkillsResponse(BaseModel):
    items: list[SkillSummaryOut] = Field(description="By id.")

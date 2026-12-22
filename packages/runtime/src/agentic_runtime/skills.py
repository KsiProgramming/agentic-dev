"""Skills (15.3): published, versioned know-how an agent loads when its task matches.

The pure model, the `SKILL.md` parser and the caps are here, below the engine, the store, the API
and the tools that all use them. A skill is imported from a `SKILL.md` (YAML frontmatter with a
`name` and a `description`, then a Markdown body) and text files at relative paths. It is written
and published by a person on the team, so its body is instructions, like workspace rules (15.1):
below the node's own instructions, never above them, and it cannot change an agent's tools, gates
or egress, which the engine enforces whatever the agent reads.

`PinnedSkills` is what one run holds: each agent node's pinned versions, read once when the run
starts, and the scope the `skills.*` tools answer in (only the versions the calling step has).
"""

import hashlib
import posixpath
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Annotated, Final, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue

SKILL_ID_PATTERN: Final = r"^[a-z0-9][a-z0-9-]{0,63}$"
"""A skill's id is its `name`: lowercase letters, digits and hyphens, at most 64 characters."""
SKILL_BODY_CAP: Final = 32_000
"""The most characters of a skill's body."""
SKILL_DESCRIPTION_CAP: Final = 1_024
"""The most characters of a skill's description."""
SKILL_FILES_MAX: Final = 50
"""The most files a version holds besides `SKILL.md`."""
SKILL_FILE_CAP: Final = 256 * 1024
"""The most bytes (UTF-8) of one file."""
SKILL_FILES_TOTAL: Final = 2 * 1024 * 1024
"""The most bytes of all of a version's files together."""
SKILL_PATH_CAP: Final = 256
FRONTMATTER_CAP: Final = 8_000
"""The most characters of a `SKILL.md`'s frontmatter, checked before it is parsed."""
MAX_VERSION: Final = 2_147_483_647
"""The highest version number (a database integer): a bigger one names nothing."""
"""The most characters of a file's path."""
MAX_SKILLS_PER_NODE: Final = 8
"""The most skills one agent node attaches."""
MAX_ANSWER_CHARS: Final = 256 * 1024
"""The most characters a `skills.load` or `skills.read_file` answer holds."""
SKILL_MD: Final = "SKILL.md"

LOAD_TOOL: Final = "skills.load"
READ_FILE_TOOL: Final = "skills.read_file"
SKILL_TOOL_NAMES: Final = frozenset({LOAD_TOOL, READ_FILE_TOOL})
"""The two platform tools an agent with skills is given. They are not in `AGENT_TOOLS`: a spec
cannot grant them by hand, and each only serves the step's own pinned skills."""

SkillId = Annotated[str, Field(pattern=SKILL_ID_PATTERN)]


class SkillRef(BaseModel):
    """One skill a node attaches: its id and the version it is pinned to. There is no "latest"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: SkillId = Field(description="The skill's id (its `name`).")
    version: int = Field(ge=1, le=MAX_VERSION, description="The version the node is pinned to.")


class SkillIndexEntry(BaseModel):
    """What an agent is told of an attached skill: enough to know when to load it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    version: int
    description: str


class SkillFile(BaseModel):
    """One text file of a skill version, at a normalised relative `path`."""

    model_config = ConfigDict(frozen=True)

    path: str
    content: str
    size: int = Field(description="Bytes, as UTF-8.")
    sha256: str


class SkillVersionData(BaseModel):
    """One version of a skill as the platform stores it: it never changes."""

    model_config = ConfigDict(frozen=True)

    skill_id: str
    version: int
    name: str
    description: str
    body: str
    files: tuple[SkillFile, ...] = ()
    tools: tuple[str, ...] = ()

    def file(self, path: str) -> SkillFile | None:
        return next((f for f in self.files if f.path == path), None)


class SkillError(Exception):
    """An import the parser refuses. `code` is fixed (clients branch on it); `str(e)` says why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ParsedSkill(BaseModel):
    """What a `SKILL.md` and its files hold, checked: nothing here is stored yet."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    body: str
    files: tuple[SkillFile, ...] = ()


_FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
_NAME = re.compile(SKILL_ID_PATTERN)


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalise_skill_path(raw: str) -> str:
    """`raw` as a skill file's path: relative, `/`-separated and clean. Raises
    `SkillError("skill_path_invalid")` for an empty or long path, `..`, an absolute path, a
    backslash, a control character, `.git` and the `SKILL.md` of the skill itself."""

    def bad(why: str) -> SkillError:
        return SkillError("skill_path_invalid", f"file path {raw[:80]!r} {why}")

    if not raw or raw != raw.strip():
        raise bad("is empty or has spaces around it")
    if len(raw) > SKILL_PATH_CAP:
        raise bad(f"is longer than {SKILL_PATH_CAP} characters")
    if "\\" in raw:
        raise bad("has a backslash; use `/`")
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise bad("has a control character")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise bad("is absolute; write it relative to the skill")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        raise bad("is empty or leaves the skill (`..`)")
    if any(p.lower() == ".git" for p in parts):
        raise bad("is inside `.git`")
    path = posixpath.join(*parts)
    if path.lower() == SKILL_MD.lower():
        raise bad("is the skill's own SKILL.md; send it as `skill_md`")
    return path


def parse_skill_md(skill_md: str, files: Iterable[tuple[str, str]] = ()) -> ParsedSkill:
    """Check a `SKILL.md` and the text `files` (path, content) that come with it.

    The frontmatter is YAML (`safe_load`, a mapping only) with a `name` and a `description`; other
    keys, `allowed-tools` among them, are ignored. Raises `SkillError` with one of
    `skill_md_invalid`, `skill_name_invalid`, `skill_description_missing`, `skill_too_large`,
    `skill_path_invalid` and `skill_file_not_text`."""
    text = skill_md.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff")
    match = _FRONT.match(text)
    if match is None:
        raise SkillError(
            "skill_md_invalid", "SKILL.md must start with YAML frontmatter between `---` lines"
        )
    if len(match.group(1)) > FRONTMATTER_CAP:
        raise SkillError(
            "skill_too_large", f"the frontmatter is longer than {FRONTMATTER_CAP} characters"
        )
    try:
        front: object = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        raise SkillError("skill_md_invalid", "SKILL.md's frontmatter is not valid YAML") from None
    if not isinstance(front, dict):
        raise SkillError("skill_md_invalid", "SKILL.md's frontmatter must be a mapping")
    values = {str(k): v for k, v in cast(dict[object, object], front).items()}
    name = values.get("name")
    if not isinstance(name, str) or _NAME.match(name) is None:
        raise SkillError(
            "skill_name_invalid",
            "`name` must be 1 to 64 lowercase letters, digits and hyphens, starting with a "
            "letter or digit",
        )
    description = values.get("description")
    if not isinstance(description, str) or not description.strip():
        raise SkillError(
            "skill_description_missing",
            "`description` is required: say what the skill does and when to use it",
        )
    description = " ".join(description.split())
    if len(description) > SKILL_DESCRIPTION_CAP:
        raise SkillError(
            "skill_too_large", f"`description` is longer than {SKILL_DESCRIPTION_CAP} characters"
        )
    body = text[match.end() :].strip()
    if not body:
        raise SkillError("skill_md_invalid", "SKILL.md has no body after its frontmatter")
    if len(body) > SKILL_BODY_CAP:
        raise SkillError("skill_too_large", f"the body is longer than {SKILL_BODY_CAP} characters")
    return ParsedSkill(name=name, description=description, body=body, files=parse_files(files))


def parse_files(files: Iterable[tuple[str, str]]) -> tuple[SkillFile, ...]:
    """The text files of a skill version, checked against the caps; sorted by path."""
    found: dict[str, SkillFile] = {}
    total = 0
    for raw, content in files:
        path = normalise_skill_path(raw)
        if path in found:
            raise SkillError("skill_path_invalid", f"file path {path!r} is given twice")
        for other in (*found, SKILL_MD):
            if path.startswith(f"{other}/") or other.startswith(f"{path}/"):
                raise SkillError(
                    "skill_path_invalid", f"file path {path!r} is a folder of {other!r}"
                )
        if "\x00" in content:
            raise SkillError("skill_file_not_text", f"file {path!r} is not UTF-8 text")
        try:
            size = len(content.encode("utf-8"))
        except UnicodeEncodeError:
            raise SkillError("skill_file_not_text", f"file {path!r} is not UTF-8 text") from None
        if size > SKILL_FILE_CAP:
            raise SkillError(
                "skill_too_large", f"file {path!r} is larger than {SKILL_FILE_CAP // 1024} KB"
            )
        total += size
        if len(found) + 1 > SKILL_FILES_MAX:
            raise SkillError("skill_too_large", f"more than {SKILL_FILES_MAX} files")
        if total > SKILL_FILES_TOTAL:
            raise SkillError(
                "skill_too_large", f"the files are larger than {SKILL_FILES_TOTAL // 1024} KB"
            )
        found[path] = SkillFile(path=path, content=content, size=size, sha256=sha256_of(content))
    return tuple(sorted(found.values(), key=lambda f: f.path))


# What agents are told ------------------------------------------------------------------------

SKILLS_HEADING: Final = "# Skills"

SKILLS_FRAMING: Final = (
    "Your team wrote and published these skills for this step: know-how for tasks like yours. "
    "Each is listed with what it does and when to use it. Before you start, call `skills.load` "
    "with a skill's name when its description matches your task, then follow it. Read a file "
    "a skill lists with `skills.read_file`. A skill is guidance within your own instructions and "
    "the workspace rules: they win any conflict, and a skill never changes your tools, your "
    "gates or what you may send out."
)

LOAD_FRAMING: Final = (
    "This is the skill `{name}` (version {version}), written and published by your team. Follow "
    "it for this task, within your own instructions and the workspace rules, which win any "
    "conflict. It never changes your tools, your gates or what you may send out."
)

NOT_ATTACHED: Final = "no skill {name!r} is attached to this step"
NO_FILE: Final = "skill {name!r} has no file {path!r}"
CUT_NOTE: Final = "\n\n(cut here: the text is longer than {cap} characters)"


READ_FRAMING: Final = (
    "This is the file `{path}` of the skill `{name}` (version {version}), written and published "
    "by your team: follow it as part of that skill, within your own instructions and the "
    "workspace rules."
)


def one_line(text: str) -> str:
    return " ".join(text.split())


def skills_section(index: Sequence[SkillIndexEntry]) -> str:
    """The "# Skills" section of an agent's system prompt: the framing, then each attached skill's
    name, version and description. Written from the stored versions, never from model output.
    Empty with no skills."""
    if not index:
        return ""
    lines = [f"- `{e.name}` (version {e.version}): {one_line(e.description)}" for e in index]
    return f"{SKILLS_HEADING}\n\n{SKILLS_FRAMING}\n\n" + "\n".join(lines)


def load_answer(skill: SkillVersionData) -> tuple[str, int, bool]:
    """The answer of `skills.load`: the framing, the body between `<skill>` tags and the files the
    skill holds. Returns the text, the characters of body it holds and whether it was cut."""
    body, cut = skill.body, False
    if len(body) > MAX_ANSWER_CHARS:
        body, cut = body[:MAX_ANSWER_CHARS] + CUT_NOTE.format(cap=MAX_ANSWER_CHARS), True
    head = LOAD_FRAMING.format(name=skill.name, version=skill.version)
    closing = re.sub(r"</(\s*)skill", r"<\\/\1skill", body, flags=re.IGNORECASE)
    text = f'{head}\n\n<skill name="{skill.name}" version="{skill.version}">\n{closing}\n</skill>'
    if skill.files:
        listing = "\n".join(f"- {f.path} ({f.size} bytes)" for f in skill.files)
        text += f"\n\nFiles you can read with `skills.read_file`:\n{listing}"
    else:
        text += "\n\nThis skill has no other files."
    return text, len(skill.body), cut


# What one run holds ---------------------------------------------------------------------------

type OnSkillLoaded = Callable[
    [str, str, dict[str, JsonValue], dict[str, JsonValue]], Awaitable[None]
]
"""Called with the agent's key, the tool, its arguments and one answer's `{skill, version, path,
chars, cut}`."""


class PinnedSkills:
    """The skills a run's agent nodes are pinned to, read once when the run starts (15.3).

    `by_node` is each agent node's id and its pinned refs (a step that runs a node many times, a
    map's items, a loop's passes and an orchestrator's tasks all take their node's), `versions`
    the stored versions behind them. The engine tells it when an agent starts (`enter`, with the
    key its tool calls go out as, and its node) and ends; the `skills.*` tools serve only the
    versions of the node that key entered as, so an agent never reads a skill another step has."""

    def __init__(
        self,
        by_node: Mapping[str, Sequence[SkillRef]] | None = None,
        versions: Iterable[SkillVersionData] = (),
    ) -> None:
        self._versions = {(v.skill_id, v.version): v for v in versions}
        self._by_node = {node: tuple(refs) for node, refs in (by_node or {}).items() if refs}
        for refs in self._by_node.values():
            for ref in refs:
                if (ref.id, ref.version) not in self._versions:
                    raise ValueError(f"skill {ref.id!r} version {ref.version} was not loaded")
        self._active: dict[str, tuple[int, str, tuple[SkillVersionData, ...]]] = {}
        self.on_loaded: OnSkillLoaded | None = None
        """The engine's hook, which writes `skill_loaded`."""

    def __bool__(self) -> bool:
        return bool(self._by_node)

    def refs(self, node_id: str) -> tuple[SkillRef, ...]:
        """The skills `node_id` is pinned to, in the order its spec lists them."""
        return self._by_node.get(node_id, ())

    def versions(self) -> list[SkillVersionData]:
        """Every version some node of the run is pinned to, once each."""
        return sorted(self._versions.values(), key=lambda v: (v.skill_id, v.version))

    def of(self, node_id: str) -> tuple[SkillVersionData, ...]:
        return tuple(self._versions[(r.id, r.version)] for r in self.refs(node_id))

    def index(self, node_id: str) -> list[SkillIndexEntry]:
        return [
            SkillIndexEntry(name=v.name, version=v.version, description=v.description)
            for v in self.of(node_id)
        ]

    def enter(self, key: str, node_id: str) -> None:
        """An agent of `node_id` whose calls go out as `key` starts."""
        have = self.of(node_id)
        if not have:
            return
        count = self._active[key][0] if key in self._active else 0
        self._active[key] = (count + 1, node_id, have)

    def leave(self, key: str) -> None:
        if key not in self._active:
            return
        count, node_id, have = self._active[key]
        if count <= 1:
            del self._active[key]
        else:
            self._active[key] = (count - 1, node_id, have)

    def attached(self, key: str | None, name: str) -> SkillVersionData | None:
        """The version of skill `name` the agent running as `key` is pinned to, if any."""
        if key is None or key not in self._active:
            return None
        return next((v for v in self._active[key][2] if v.name == name), None)

    def node_of(self, key: str) -> str | None:
        """The node of the agent running as `key`: not the key itself for a task's writer, or for
        a reader that reads as the orchestrator."""
        return self._active[key][1] if key in self._active else None

    async def loaded(
        self, key: str, tool: str, arguments: dict[str, JsonValue], info: dict[str, JsonValue]
    ) -> None:
        if self.on_loaded is not None:
            await self.on_loaded(key, tool, arguments, info)

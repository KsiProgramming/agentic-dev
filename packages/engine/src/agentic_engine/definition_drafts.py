"""Definitions drafted from a Markdown file (15.5), pure.

An agent reads a file and submits a draft of a tool, a skill or a template's publishing details; a
person edits it and saves it through the usual forms. This module holds what the agent submits and
the platform's checks of it. The checks reuse the rules the forms apply (the tool path rule,
`schema_problem`, `parse_skill_md`, `check_parameters`), so a draft that passes can be saved, once
the person has answered the safety questions. Nothing here saves anything.

The submission models keep their shape checks loose (types only) and leave the values to
`check_*`: one bad tool out of eight must be refused on its own, not as a schema error that loses
the other seven. The file's text and the agent's words are data: nothing here interprets them.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Final, Literal, Protocol, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.architect_goal_file import Section, outline, outline_hint
from agentic_engine.nodes import AGENT_TOOLS
from agentic_engine.ports import schema_problem
from agentic_engine.templates.parameters import (
    MAX_PARAMETERS,
    TEMPLATE_ICONS,
    TemplateParameter,
    check_parameters,
)
from agentic_runtime.custom_tools import (
    DESCRIPTION_CAP,
    TIMEOUT_DEFAULT_S,
    TIMEOUT_MAX_S,
    TOOL_ID_PATTERN,
    valid_path,
)
from agentic_runtime.skills import SkillError, parse_skill_md

DEFINITION_KINDS: Final = ("tool", "skill", "template")
DefinitionKind = Literal["tool", "skill", "template"]

MAX_TOOL_DRAFTS: Final = 8
"""The most tools one file gives; the rest are listed with `over_limit`."""
MAX_NOT_DRAFTED: Final = 40
MAX_REMARK: Final = 300
TEMPLATE_NAME_CAP: Final = 80
TEMPLATE_DESCRIPTION_CAP: Final = 500
"""The publish sheet's limits (`PublishTemplateRequest`)."""

Question = Literal["writes", "reads_private", "reads_untrusted", "sends_out"]
"""The safety questions a person answers; a draft only quotes what the file says about them."""

NotDraftedReason = Literal[
    "method_not_post", "path_parameters", "not_json", "unclear", "over_limit"
]
"""Why an endpoint of the file cannot be a team tool (15.4's tools send `POST` with a JSON body
to a fixed path)."""


class _Submitted(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SaidAbout(_Submitted):
    """What the file says about one of the safety questions: shown, never selected."""

    question: Question
    says: str
    section: str


class DraftedTool(_Submitted):
    id: str
    description: str
    method: str
    base_url: str = ""
    path: str
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None = None
    timeout_s: int = TIMEOUT_DEFAULT_S
    sections: list[str] = Field(default_factory=list[str])
    said_about: list[SaidAbout] = Field(default_factory=list[SaidAbout])


class NotDrafted(_Submitted):
    title: str
    method: str = ""
    path: str = ""
    reason: NotDraftedReason
    sections: list[str] = Field(default_factory=list[str])


class ToolSetSubmission(_Submitted):
    tools: list[DraftedTool] = Field(default_factory=list[DraftedTool])
    not_drafted: list[NotDrafted] = Field(default_factory=list[NotDrafted])


class DraftedSkill(_Submitted):
    name: str
    description: str
    body: str
    tools: list[str] = Field(default_factory=list[str])
    sections: list[str] = Field(default_factory=list[str])


class SkillSubmission(_Submitted):
    skill: DraftedSkill | None = None


class DraftedTemplate(_Submitted):
    name: str
    description: str = ""
    icon: str
    parameters: list[TemplateParameter] = Field(default_factory=list[TemplateParameter])
    sections: list[str] = Field(default_factory=list[str])


class TemplateSubmission(_Submitted):
    template: DraftedTemplate | None = None


class DraftIssue(BaseModel):
    """One thing wrong with a submission: `item` names the part (`tools[2]`, `skill`), `field`
    the field of it."""

    model_config = ConfigDict(frozen=True)

    item: str
    field: str
    code: str
    message: str


class RejectedTool(BaseModel):
    """A tool that did not pass the checks after the last round: listed, never offered."""

    id: str
    method: str = ""
    path: str = ""
    problems: list[DraftIssue]


class ToolSetResult(BaseModel):
    tools: list[DraftedTool] = Field(default_factory=list[DraftedTool])
    not_drafted: list[NotDrafted] = Field(default_factory=list[NotDrafted])
    rejected: list[RejectedTool] = Field(default_factory=list[RejectedTool])


# ---- the shared checks


class _Cited:
    """The file's sections and the checks of the ids that cite them."""

    def __init__(self, text: str, name: str) -> None:
        self.sections: list[Section] = outline(text, name)
        self.ids = {s.id for s in self.sections}
        self.marked = "§" in text

    def check(
        self, item: str, field: str, cited: Sequence[str], *, required: bool = True
    ) -> list[DraftIssue]:
        issues: list[DraftIssue] = []
        if required and not cited:
            issues.append(
                DraftIssue(
                    item=item,
                    field=field,
                    code="missing_citation",
                    message="cite the sections of the file it comes from, e.g. "
                    f'["{self.sections[0].id}"]. The sections: {outline_hint(self.sections)}',
                )
            )
        issues += [
            DraftIssue(
                item=item,
                field=field,
                code="unknown_section",
                message=f"{token[:20]!r} is not a section of the file. The sections: "
                f"{outline_hint(self.sections)}",
            )
            for token in cited
            if token not in self.ids
        ]
        return issues

    def marker(self, item: str, field: str, text: str) -> list[DraftIssue]:
        """A `§` in the drafted text itself (lesson 20), unless the file has one."""
        if self.marked or "§" not in text:
            return []
        return [
            DraftIssue(
                item=item,
                field=field,
                code="citation_in_text",
                message="write section ids only in `sections`, never in a text",
            )
        ]


_BEFORE: Final = re.compile(r"[^\s`'\"()\[\]|=,*]*$")
"""What stands right before a path in the file, back to the last space or delimiter."""
_HOST_ONLY: Final = re.compile(
    r"(?:https?://[^/]+|[\w\-]+(?:\.[\w\-]+)+(?::\d+)?|localhost(?::\d+)?"
    r"|\$\{?\w+\}?|\{\{?[\w .\-]+\}?\}|<[\w .\-]+>|[A-Za-z]+:)"
)
"""What may stand before a path without being part of it: a host, a placeholder for one, or a
label such as `POST:`."""


def _written(path: str, base_url: str, text: str) -> bool:
    """Whether `path` is written in `text` as a whole path: not only as the start of a longer
    one, nor as the end of one (`/notes` in `/admin/notes`) unless what stands before it is the
    base URL, its path or a host."""
    if not path:
        return False
    after = r"(?![A-Za-z0-9_~%\-]|/[A-Za-z0-9_{:<]|\.[A-Za-z0-9])"
    base = base_url.rstrip("/")
    for found in re.finditer(re.escape(path) + after, text):
        before = _BEFORE.search(text, max(0, found.start() - 300), found.start())
        lead = before.group(0) if before else ""
        if not lead or _HOST_ONLY.fullmatch(lead):
            return True
        if base and (lead == base or (lead.startswith("/") and base.endswith(lead))):
            return True
    return False


def _url_written(url: str, text: str) -> bool:
    """A base URL is written in the file: as it stands, or as the start of a longer URL."""
    stripped = url.rstrip("/")
    after = r"(?![A-Za-z0-9\-]|\.[A-Za-z0-9]|:[0-9])"
    return bool(stripped) and re.search(re.escape(stripped) + after, text) is not None


_KEYWORDS: Final = frozenset(
    {
        "$schema",
        "$id",
        "$ref",
        "$defs",
        "$comment",
        "$anchor",
        "definitions",
        "title",
        "description",
        "type",
        "properties",
        "required",
        "additionalProperties",
        "patternProperties",
        "propertyNames",
        "items",
        "prefixItems",
        "contains",
        "enum",
        "const",
        "default",
        "examples",
        "format",
        "pattern",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
        "minContains",
        "maxContains",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
        "dependentRequired",
        "dependentSchemas",
        "unevaluatedProperties",
        "unevaluatedItems",
        "deprecated",
        "readOnly",
        "writeOnly",
        "contentEncoding",
        "contentMediaType",
        "nullable",
    }
)
_SUBSCHEMA_MAPS: Final = (
    "properties",
    "patternProperties",
    "$defs",
    "definitions",
    "dependentSchemas",
)
_SUBSCHEMAS: Final = (
    "items",
    "additionalProperties",
    "propertyNames",
    "contains",
    "not",
    "if",
    "then",
    "else",
    "unevaluatedProperties",
    "unevaluatedItems",
    "prefixItems",
    "allOf",
    "anyOf",
    "oneOf",
)


def unknown_keywords(schema: object) -> list[str]:
    """Keys of the subschemas of `schema` that are no JSON Schema keyword (`x-` keys are): a
    validator ignores them, but in a draft they are what a model garbled."""
    found: list[str] = []
    if isinstance(schema, list):
        for item in cast(list[object], schema):
            found += unknown_keywords(item)
        return found
    if not isinstance(schema, dict):
        return found
    for key, value in cast(dict[str, object], schema).items():
        if key in _SUBSCHEMA_MAPS and isinstance(value, dict):
            for child in cast(dict[str, object], value).values():
                found += unknown_keywords(child)
        elif key in _SUBSCHEMAS:
            found += unknown_keywords(value)
        elif key not in _KEYWORDS and not key.startswith("x-"):
            found.append(key)
    return found


_HIDDEN: Final = re.compile(
    "<!--|[\u0000\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
    "\U000e0000-\U000e007f]"
)
"""What a person reading a drafted text would not see and an agent would: HTML comments, and the
invisible, direction and tag characters. (`U+200D` joins emoji and is left alone.)"""


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, child in cast(dict[str, object], value).items():
            yield key
            yield from _strings(child)
    elif isinstance(value, list):
        for child in cast(list[object], value):
            yield from _strings(child)


def _hidden(item: str, field: str, *values: object) -> list[DraftIssue]:
    if not any(_HIDDEN.search(s) for value in values for s in _strings(value)):
        return []
    return [
        DraftIssue(
            item=item,
            field=field,
            code="hidden_text",
            message="remove the HTML comments and invisible characters: a person could not see "
            "them",
        )
    ]


def _has_parameters(path: str) -> bool:
    return any(c in path for c in "{}<>?#") or any(s.startswith(":") for s in path.split("/"))


def _tool_issues(item: str, tool: DraftedTool, text: str, cited: _Cited) -> list[DraftIssue]:
    issues: list[DraftIssue] = []

    def add(field: str, code: str, message: str) -> None:
        issues.append(DraftIssue(item=item, field=field, code=code, message=message))

    if re.fullmatch(TOOL_ID_PATTERN, tool.id) is None:
        add(
            "id",
            "id_invalid",
            "`id` is lowercase letters, digits and underscores, starting with a letter, at most 48",
        )
    if not tool.description.strip() or len(tool.description) > DESCRIPTION_CAP:
        add("description", "description_invalid", f"1 to {DESCRIPTION_CAP} characters")
    if tool.method.strip().upper() != "POST":
        add(
            "method",
            "method_not_post",
            "only `POST` endpoints can be tools; move this one to `not_drafted`",
        )
    if _has_parameters(tool.path):
        add(
            "path",
            "path_parameters",
            "a path with parameters or a query cannot be a tool; move this one to `not_drafted`",
        )
    elif not valid_path(tool.path):
        add("path", "path_invalid", "a path starts with `/`, without spaces, host or query")
    elif not _written(tool.path, tool.base_url, text):
        add("path", "path_not_in_file", "write the path exactly as the file writes it")
    if tool.base_url:
        parts = urlsplit(tool.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            add("base_url", "base_url_invalid", "a base URL starts with http:// or https://")
        elif not _url_written(tool.base_url, text):
            add("base_url", "base_url_not_in_file", "write the base URL as the file does")
    for field, schema in (
        ("input_schema", tool.input_schema),
        ("output_schema", tool.output_schema),
    ):
        if schema is None:
            continue
        if (why := schema_problem(schema)) is not None:
            add(field, f"{field}_invalid", why)
        elif unknown := unknown_keywords(schema):
            add(
                field,
                "unknown_keyword",
                f"{unknown[0][:40]!r} is not a JSON Schema keyword; remove it",
            )
    if not 1 <= tool.timeout_s <= TIMEOUT_MAX_S:
        add("timeout_s", "timeout_invalid", f"1 to {TIMEOUT_MAX_S} seconds")
    issues += cited.check(item, "sections", tool.sections)
    for index, remark in enumerate(tool.said_about):
        field = f"said_about[{index}]"
        if not remark.says.strip() or len(remark.says) > MAX_REMARK:
            add(field, "remark_invalid", f"`says` is 1 to {MAX_REMARK} characters")
        issues += cited.check(item, field, [remark.section])
    issues += _hidden(
        item,
        "description",
        tool.description,
        tool.input_schema,
        tool.output_schema,
        [r.says for r in tool.said_about],
    )
    words = json.dumps(
        [tool.description, tool.input_schema, tool.output_schema], ensure_ascii=False
    )
    issues += cited.marker(item, "description", words)
    return issues


def check_tools(submission: ToolSetSubmission, text: str, name: str = "") -> list[DraftIssue]:
    """Every problem of a tool set against the file `text` (named `name`), in order."""
    cited = _Cited(text, name)
    issues: list[DraftIssue] = []
    seen: set[str] = set()
    for index, tool in enumerate(submission.tools):
        item = f"tools[{index}]"
        issues += _tool_issues(item, tool, text, cited)
        if tool.id in seen:
            issues.append(
                DraftIssue(
                    item=item, field="id", code="duplicate_id", message=f"{tool.id!r} is used twice"
                )
            )
        seen.add(tool.id)
        if index >= MAX_TOOL_DRAFTS:
            issues.append(
                DraftIssue(
                    item=item,
                    field="id",
                    code="over_limit",
                    message=f"at most {MAX_TOOL_DRAFTS} tools; list the others in `not_drafted` "
                    "with reason `over_limit`",
                )
            )
    if len(submission.not_drafted) > MAX_NOT_DRAFTED:
        issues.append(
            DraftIssue(
                item="not_drafted",
                field="not_drafted",
                code="too_many",
                message=f"at most {MAX_NOT_DRAFTED} entries",
            )
        )
    for index, entry in enumerate(submission.not_drafted[:MAX_NOT_DRAFTED]):
        issues += cited.check(f"not_drafted[{index}]", "sections", entry.sections, required=False)
    return issues


_MOVED: Final[tuple[NotDraftedReason, ...]] = ("method_not_post", "path_parameters", "over_limit")


def settle_tools(
    submission: ToolSetSubmission, issues: Iterable[DraftIssue], text: str, name: str = ""
) -> ToolSetResult:
    """The result kept when no round is left: the tools without a problem, those the platform
    cannot call listed with why, and the others listed with their problems."""
    by_item: dict[str, list[DraftIssue]] = {}
    for issue in issues:
        by_item.setdefault(issue.item, []).append(issue)
    known = _Cited(text, name).ids
    result = ToolSetResult(
        not_drafted=[
            e.model_copy(update={"sections": [s for s in e.sections if s in known]})
            for e in submission.not_drafted[:MAX_NOT_DRAFTED]
        ]
    )
    for index, tool in enumerate(submission.tools):
        found = by_item.get(f"tools[{index}]", [])
        if not found:
            result.tools.append(tool)
            continue
        codes = {i.code for i in found}
        reason: NotDraftedReason | None = None
        for moved in _MOVED:
            if moved in codes:
                reason = moved
                break
        if reason is not None:
            result.not_drafted.append(
                NotDrafted(
                    title=tool.id[:64],
                    method=tool.method,
                    path=tool.path,
                    reason=reason,
                    sections=[s for s in tool.sections if s in known],
                )
            )
        else:
            result.rejected.append(
                RejectedTool(id=tool.id[:64], method=tool.method, path=tool.path, problems=found)
            )
    return result


_MARKS: Final = "[`*_>#|\"'\u201c\u201d\u2018\u2019]"


def _plain(text: str) -> str:
    plain = re.sub(_MARKS, " ", text)
    return " ".join(plain.split()).casefold().strip(" .:;")


def quoted_from(says: str, text: str) -> bool:
    """Whether `says` is in the file word for word, spacing and Markdown marks aside."""
    words = _plain(says)
    return bool(words) and words in _plain(text)


def fields_not_in_file(schema: Mapping[str, JsonValue], text: str) -> list[str]:
    """The property names of `schema` (dotted for nested ones) the file never writes."""
    missing: list[str] = []

    def walk(node: object, prefix: str) -> None:
        if isinstance(node, list):
            for child in cast(list[object], node):
                walk(child, prefix)
        if not isinstance(node, dict):
            return
        item = cast(dict[str, object], node)
        properties = item.get("properties")
        if isinstance(properties, dict):
            for key, child in cast(dict[str, object], properties).items():
                dotted = f"{prefix}{key}"
                pattern = rf"(?<![A-Za-z0-9_]){re.escape(key)}(?![A-Za-z0-9_])"
                if re.search(pattern, text) is None:
                    missing.append(dotted)
                walk(child, f"{dotted}.")
        for key in _SUBSCHEMAS:
            walk(item.get(key), prefix)
        for key in _SUBSCHEMA_MAPS:
            children = item.get(key)
            if key != "properties" and isinstance(children, dict):
                for child in cast(dict[str, object], children).values():
                    walk(child, prefix)

    walk(schema, "")
    return missing


class HasEndpoint(Protocol):
    @property
    def connection_id(self) -> str: ...
    @property
    def kind(self) -> str: ...
    @property
    def base_url(self) -> str: ...


def _normalised(url: str) -> str | None:
    """A URL with its scheme and host in lower case and no default port, or `None`."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = parts.hostname
    if scheme not in ("http", "https") or not host or "@" in parts.netloc:
        return None
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != (443 if scheme == "https" else 80):
        host = f"{host}:{port}"
    return f"{scheme}://{host}{parts.path}"


def match_connection[C: HasEndpoint](
    base_url: str, path: str, connections: Iterable[C]
) -> tuple[C, str] | None:
    """The HTTP connection whose `base_url` starts the tool's full URL at a path boundary (the
    longest wins), and the path left after it."""
    full = _normalised(base_url.rstrip("/") + path)
    if full is None:
        return None
    best: tuple[C, str, int] | None = None
    for connection in connections:
        if connection.kind != "http":
            continue
        prefix = _normalised(connection.base_url)
        if prefix is None:
            continue
        prefix = prefix.rstrip("/")
        if not full.startswith(prefix + "/"):
            continue
        rest = full[len(prefix) :]
        if best is None or len(prefix) > best[2]:
            best = (connection, rest, len(prefix))
    return None if best is None else (best[0], best[1])


_YAML_UNSAFE = re.compile(r"[\u007f-\u009f\u2028\u2029\ufeff\ufffe\uffff]")


def _quoted(text: str) -> str:
    return _YAML_UNSAFE.sub(
        lambda m: f"\\u{ord(m.group(0)):04x}", json.dumps(text, ensure_ascii=False)
    )


def compose_skill_md(name: str, description: str, body: str) -> str:
    """The `SKILL.md` of a drafted skill, written as the web's edit form writes it."""
    return f"---\nname: {_quoted(name)}\ndescription: {_quoted(description)}\n---\n\n{body}\n"


def check_skill(skill: DraftedSkill, text: str, name: str = "") -> list[DraftIssue]:
    cited = _Cited(text, name)
    issues: list[DraftIssue] = []
    try:
        parse_skill_md(compose_skill_md(skill.name, skill.description, skill.body))
    except SkillError as error:
        field = {"skill_name_invalid": "name", "skill_description_missing": "description"}.get(
            error.code, "body"
        )
        issues.append(DraftIssue(item="skill", field=field, code=error.code, message=error.message))
    issues += [
        DraftIssue(
            item="skill",
            field="tools",
            code="unknown_tool",
            message=f"{tool[:60]!r} is not a tool a step can be granted: {', '.join(AGENT_TOOLS)}",
        )
        for tool in skill.tools
        if tool not in AGENT_TOOLS
    ]
    issues += cited.check("skill", "sections", skill.sections)
    issues += cited.marker("skill", "body", skill.description + skill.body)
    issues += _hidden("skill", "body", skill.description, skill.body)
    return issues


def check_template(
    template: DraftedTemplate, spec: Mapping[str, object], text: str, name: str = ""
) -> list[DraftIssue]:
    """The publishing details against the workflow's `spec`: the publish sheet's limits and
    `check_parameters`."""
    cited = _Cited(text, name)
    issues: list[DraftIssue] = []

    def add(field: str, code: str, message: str) -> None:
        issues.append(DraftIssue(item="template", field=field, code=code, message=message))

    if not template.name.strip() or len(template.name.strip()) > TEMPLATE_NAME_CAP:
        add("name", "name_invalid", f"1 to {TEMPLATE_NAME_CAP} characters")
    if len(template.description) > TEMPLATE_DESCRIPTION_CAP:
        add("description", "description_invalid", f"at most {TEMPLATE_DESCRIPTION_CAP} characters")
    if template.icon not in TEMPLATE_ICONS:
        add("icon", "unknown_icon", f"one of: {', '.join(TEMPLATE_ICONS)}")
    if len(template.parameters) > MAX_PARAMETERS:
        add("parameters", "too_many", f"at most {MAX_PARAMETERS} parameters")
    else:
        for issue in check_parameters(spec, template.parameters):
            add(f"parameters[{issue.index}].{issue.field}", issue.code, issue.message)
    issues += cited.check("template", "sections", template.sections)
    words = json.dumps(
        [template.name, template.description, [p.title for p in template.parameters]]
        + [p.description for p in template.parameters],
        ensure_ascii=False,
    )
    issues += cited.marker("template", "description", words)
    issues += _hidden(
        "template",
        "description",
        template.name,
        template.description,
        [p.model_dump(mode="json") for p in template.parameters],
    )
    return issues

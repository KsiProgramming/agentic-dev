"""The `definitions` MCP server: the single tool an agent hands a drafted definition in with
(15.5).

The server is opened per draft with a `DefinitionSession` the caller holds: the file, the kind
and (for a template) the workflow's spec. The agent has no other tool, and no workflow agent can
be given this one. The platform checks each submission and answers with the problems, for at most
`MAX_ROUNDS` rounds; the caller reads what was kept from the session afterwards. Nothing here
stores or publishes anything.
"""

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, Final, Literal, cast

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field, JsonValue, ValidationError

from agentic_engine.definition_drafts import (
    MAX_TOOL_DRAFTS,
    DefinitionKind,
    DraftedTool,
    DraftIssue,
    NotDrafted,
    RejectedTool,
    SkillSubmission,
    TemplateSubmission,
    ToolSetResult,
    ToolSetSubmission,
    check_skill,
    check_template,
    check_tools,
    settle_tools,
)
from agentic_engine.nodes import AGENT_TOOLS
from agentic_engine.templates.parameters import TEMPLATE_ICONS
from agentic_engine.tool_manifests import DEFINITION_TOOLS
from agentic_tools.strict import strict_tool

log = logging.getLogger(__name__)

SERVER_NAME: Final = "definitions"
TOOLS: Final = frozenset(name.removeprefix(f"{SERVER_NAME}.") for name in DEFINITION_TOOLS)
MAX_ROUNDS: Final = 3
MAX_PROBLEMS: Final = 30
"""The most problems one answer names."""

CLOSED_VALID: Final = "the draft was accepted; end your work with a short note, call nothing"
CLOSED_SPENT: Final = f"all {MAX_ROUNDS} rounds are used; end your work with a short note"

TOOL_REFERENCE: Final = (
    "Each entry of `tools` is an object with exactly these fields: "
    "`id` (string, lowercase letters, digits and underscores, e.g. `find_owner`), "
    "`description` (string, up to 1024 characters, what it does and when to call it), "
    "`method` (the endpoint's HTTP method as written), "
    '`base_url` (string, the base URL the file gives, e.g. `https://api.example.com/v1`, or ""), '
    "`path` (string, the path exactly as the file writes it, after the base URL, e.g. `/owner`), "
    '`input_schema` (a JSON Schema object with `"type": "object"` for the JSON body), '
    "`output_schema` (a JSON Schema object for the answer, or null), "
    "`timeout_s` (integer, 1 to 60), "
    '`sections` (list of section ids of the outline, e.g. ["§1.2"]), '
    "`said_about` (list, possibly empty, of {`question`: one of `writes`, `reads_private`, "
    "`reads_untrusted`, `sends_out`; `says`: up to 300 characters, what the file says about it "
    "in its own words; `section`: one section id}). "
    f"At most {MAX_TOOL_DRAFTS} tools."
)
NOT_DRAFTED_REFERENCE: Final = (
    "Each entry of `not_drafted` is {`title`: string, `method`: string, `path`: string, "
    "`reason`: one of `method_not_post`, `path_parameters`, `not_json`, `unclear`, `over_limit`; "
    "`sections`: list of section ids}."
)
SKILL_REFERENCE: Final = (
    "`skill` is null when the file has no practice to turn into a skill, else an object with "
    "exactly these fields: `name` (lowercase letters, digits and hyphens, at most 64), "
    "`description` (up to 1024 characters: what it does and when to use it, starting `Use when`), "
    "`body` (the instructions, Markdown, up to 32000 characters), "
    f"`tools` (list of the platform tools it needs, from: {', '.join(AGENT_TOOLS)}; may be empty), "
    '`sections` (list of section ids of the outline, e.g. ["§1.2"]).'
)
TEMPLATE_REFERENCE: Final = (
    "`template` is null when the file says nothing about this workflow, else an object with "
    "exactly these fields: `name` (1 to 80 characters), `description` (up to 500), "
    f"`icon` (one of: {', '.join(TEMPLATE_ICONS)}), "
    "`parameters` (list, possibly empty, of {`key`: lowercase letters, digits and underscores; "
    "`title`: up to 80; `description`: up to 300 or null; `required`: boolean; `targets`: list "
    'of {`node_id`: the step\'s id or null for the workflow itself; `path`: e.g. "args.path"}}), '
    '`sections` (list of section ids of the outline, e.g. ["§1.2"]). '
    "A target must be one of the fields listed in your input."
)


@dataclass
class DefinitionSession:
    """One draft being made: what it is checked against, the rounds so far and what is kept."""

    kind: DefinitionKind
    text: str
    name: str = ""
    spec: Mapping[str, object] | None = None
    """The workflow's spec, for a template."""
    rounds: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    closed: Literal["valid", "invalid"] | None = None
    result: dict[str, JsonValue] | None = None
    """What is kept: the accepted submission, or for tools the valid ones of the last one."""
    problems: list[DraftIssue] = field(default_factory=list[DraftIssue])
    on_round: Callable[[dict[str, Any]], Awaitable[None]] | None = None

    def outcome(self) -> Literal["ready", "nothing_found", "not_valid"]:
        if self.result is None:
            return "not_valid"
        if self.kind == "tool":
            if self.result.get("tools"):
                return "ready"
            return "not_valid" if self.result.get("rejected") else "nothing_found"
        return "ready" if self.result.get(self.kind) is not None else "nothing_found"


def _schema_problems(error: ValidationError, item: str = "submission") -> list[DraftIssue]:
    return [
        DraftIssue(
            item=item,
            field=".".join(str(p) for p in e["loc"])[:120],
            code="schema",
            message=str(e["msg"])[:200],
        )
        for e in error.errors(include_input=False)[:MAX_PROBLEMS]
    ]


def _keep(session: DefinitionSession, model: BaseModel) -> list[DraftIssue]:
    """Check a parsed submission and keep what it gives; the problems it has."""
    if isinstance(model, ToolSetSubmission):
        issues = check_tools(model, session.text, session.name)
        settled = (
            ToolSetResult(tools=model.tools, not_drafted=model.not_drafted)
            if not issues
            else settle_tools(model, issues, session.text, session.name)
        )
        session.result = settled.model_dump(mode="json")
        return issues
    if isinstance(model, SkillSubmission):
        if model.skill is None:
            session.result = {"skill": None}
            return []
        issues = check_skill(model.skill, session.text, session.name)
    else:
        assert isinstance(model, TemplateSubmission)
        if model.template is None:
            session.result = {"template": None}
            return []
        issues = check_template(model.template, session.spec or {}, session.text, session.name)
    if not issues:
        session.result = model.model_dump(mode="json")
    return issues


def _storable(value: Any) -> Any:
    """`value` without what the database cannot hold: NUL and lone surrogates."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_storable(k): _storable(v) for k, v in cast(dict[str, Any], value).items()}
    if isinstance(value, list):
        return [_storable(v) for v in cast(list[Any], value)]
    return value


def _keep_tools(session: DefinitionSession, arguments: dict[str, Any]) -> list[DraftIssue]:
    """Parse each tool and each `not_drafted` entry on its own, so one with a missing or mistyped
    field is refused alone and the others are still checked and kept."""
    parsed: list[DraftedTool] = []
    positions: list[int] = []
    entries: list[NotDrafted] = []
    broken: list[RejectedTool] = []
    issues: list[DraftIssue] = []
    for index, raw in enumerate(arguments["tools"]):
        try:
            parsed.append(DraftedTool.model_validate(raw))
            positions.append(index)
        except ValidationError as e:
            found = _schema_problems(e, f"tools[{index}]")
            issues += found
            broken.append(
                RejectedTool(
                    id=str(raw.get("id", "?"))[:64],
                    method=str(raw.get("method", ""))[:16],
                    path=str(raw.get("path", ""))[:200],
                    problems=found,
                )
            )
    for index, raw in enumerate(arguments["not_drafted"]):
        try:
            entries.append(NotDrafted.model_validate(raw))
        except ValidationError as e:
            issues += _schema_problems(e, f"not_drafted[{index}]")
    checked = _keep(session, ToolSetSubmission(tools=parsed, not_drafted=entries))
    # The checks number the tools that parsed; the agent numbers the ones it sent.
    names = {f"tools[{n}]": f"tools[{index}]" for n, index in enumerate(positions)}
    if session.result is not None:
        rejected = cast(list[JsonValue], session.result["rejected"])
        rejected += [r.model_dump(mode="json") for r in broken]
    return issues + [i.model_copy(update={"item": names.get(i.item, i.item)}) for i in checked]


class _Submitter:
    def __init__(self, session: DefinitionSession) -> None:
        self.session = session

    async def _submit(self, model: type[BaseModel], arguments: dict[str, Any]) -> str:
        session = self.session
        if session.closed is not None:
            raise ToolError(CLOSED_VALID if session.closed == "valid" else CLOSED_SPENT)
        arguments = _storable(arguments)
        if model is ToolSetSubmission:
            issues = _keep_tools(session, arguments)
        else:
            try:
                parsed = model.model_validate(arguments)
            except ValidationError as e:
                issues = _schema_problems(e)
            else:
                issues = _keep(session, parsed)
        number = len(session.rounds) + 1
        left = MAX_ROUNDS - number
        valid = not issues
        session.problems = issues
        record: dict[str, Any] = {
            "round": number,
            "valid": valid,
            "problem_codes": [i.code for i in issues][:MAX_PROBLEMS],
        }
        session.rounds.append(record)
        if session.on_round is not None:
            try:
                await session.on_round(dict(record))
            except Exception:
                log.warning("could not record round %d of a definition draft", number)
        if valid:
            session.closed = "valid"
        elif left == 0:
            session.closed = "invalid"
        answer: dict[str, Any] = {
            "valid": valid,
            "round": number,
            "rounds_left": left,
            "problems": [i.model_dump() for i in issues[:MAX_PROBLEMS]],
        }
        if any(i.code == "schema" for i in issues):
            answer["fields"] = _reference(session.kind)
        answer["next"] = (
            "Accepted. Call nothing else."
            if valid
            else "Fix every problem and call submit again with everything."
            if left
            else "No rounds are left. What passed the checks is kept."
        )
        return json.dumps(answer, ensure_ascii=False)

    async def submit_tools(
        self,
        tools: Annotated[list[dict[str, JsonValue]], Field(description=TOOL_REFERENCE)],
        not_drafted: Annotated[
            list[dict[str, JsonValue]], Field(description=NOT_DRAFTED_REFERENCE)
        ],
    ) -> str:
        """Hand in the tools drafted from the file: the only way to hand them in."""
        return await self._submit(ToolSetSubmission, {"tools": tools, "not_drafted": not_drafted})

    async def submit_skill(
        self,
        skill: Annotated[dict[str, JsonValue] | None, Field(description=SKILL_REFERENCE)],
    ) -> str:
        """Hand in the skill drafted from the file: the only way to hand it in."""
        return await self._submit(SkillSubmission, {"skill": skill})

    async def submit_template(
        self,
        template: Annotated[dict[str, JsonValue] | None, Field(description=TEMPLATE_REFERENCE)],
    ) -> str:
        """Hand in the template's publishing details: the only way to hand them in."""
        return await self._submit(TemplateSubmission, {"template": template})


def _reference(kind: DefinitionKind) -> str:
    if kind == "tool":
        return f"{TOOL_REFERENCE} {NOT_DRAFTED_REFERENCE}"
    return SKILL_REFERENCE if kind == "skill" else TEMPLATE_REFERENCE


_DESCRIPTIONS: Final[dict[str, str]] = {
    "tool": "Hand in the tools drafted from the file: the only way to hand them in. "
    f"{TOOL_REFERENCE} {NOT_DRAFTED_REFERENCE} The platform checks them and answers with the "
    f"problems; you have {MAX_ROUNDS} rounds, and each call replaces the one before.",
    "skill": "Hand in the skill drafted from the file: the only way to hand it in. "
    f"{SKILL_REFERENCE} The platform checks it; you have {MAX_ROUNDS} rounds.",
    "template": "Hand in the template's publishing details: the only way to hand them in. "
    f"{TEMPLATE_REFERENCE} The platform checks them; you have {MAX_ROUNDS} rounds.",
}

_EXAMPLES: Final[dict[str, dict[str, Any]]] = {
    "tool": {
        "tools": [
            {
                "id": "find_owner",
                "description": "Finds the team that owns a module. Call it before asking.",
                "method": "POST",
                "base_url": "https://api.example.com",
                "path": "/owner",
                "input_schema": {
                    "type": "object",
                    "properties": {"module": {"type": "string"}},
                    "required": ["module"],
                },
                "output_schema": None,
                "timeout_s": 10,
                "sections": ["§1.1"],
                "said_about": [],
            }
        ],
        "not_drafted": [],
    },
    "skill": {"skill": None},
    "template": {"template": None},
}


def build_definitions_server(session: DefinitionSession) -> MCPServer:
    submitter = _Submitter(session)
    submit: dict[DefinitionKind, Callable[..., Awaitable[str]]] = {
        "tool": submitter.submit_tools,
        "skill": submitter.submit_skill,
        "template": submitter.submit_template,
    }
    tool = strict_tool(submit[session.kind], _EXAMPLES[session.kind], name="submit")
    tool.description = _DESCRIPTIONS[session.kind]
    return MCPServer(
        SERVER_NAME,
        instructions="Hand in the drafted definition with `submit`.",
        tools=[tool],
    )

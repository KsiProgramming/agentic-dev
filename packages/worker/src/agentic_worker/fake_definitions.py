"""The stack's fake drafting agent (15.5, e2e): it reads the file it was given and hands in a
canned draft through `definitions.submit`.

Tools: one per `POST /path` the file writes (each with a `path` string argument, and a
`team_hint` the file never names when it says `[fake:invented]`), every other method listed as not
draftable. A skill: the file's first heading as its name and its text as the body. A template:
the `args.path` field of the workflow as a parameter. A file that says `[fake:nothing]` gives
nothing.
"""

import re
from typing import Final

from pydantic import JsonValue

from agentic_engine.architect_goal_file import Section, outline
from agentic_runtime import AgentRequest, AgentRun, AgentRuntime, Completed, Message
from agentic_runtime.fake import ECHO_USAGE, CallTool, FakeRun
from agentic_runtime.tools import ToolExecutor

SUBMIT: Final = "definitions.submit"
_ENDPOINT = re.compile(r"`(POST|GET|PUT|PATCH|DELETE) (/[^\s`]*)`")
_URL = re.compile(r"https?://[^\s`\"'<>)]+")
_HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_FIELD = re.compile(r'^node_id "([^"]+)", path args\.path,', re.MULTILINE)


def _block(text: str, tag: str) -> str:
    start, end = text.find(f"<{tag}>\n"), text.find(f"\n</{tag}>")
    return text[start + len(tag) + 3 : end].replace("\\u003c", "<") if 0 <= start < end else ""


def _slug(text: str, separator: str) -> str:
    return re.sub(r"[^a-z0-9]+", separator, text.lower()).strip(separator) or "draft"


def _section_of(sections: list[Section], line: int) -> str:
    inner = [s for s in sections if s.start_line <= line <= s.end_line]
    return max(inner, key=lambda s: s.level).id if inner else sections[0].id


def _tools(text: str, sections: list[Section]) -> dict[str, JsonValue]:
    base = _URL.search(text)
    tools: list[JsonValue] = []
    others: list[JsonValue] = []
    seen: set[str] = set()
    for number, line in enumerate(text.split("\n"), start=1):
        for method, path in _ENDPOINT.findall(line):
            if path in seen:
                continue
            seen.add(path)
            section = _section_of(sections, number)
            if method != "POST" or "{" in path:
                others.append(
                    {
                        "title": path,
                        "method": method,
                        "path": path,
                        "reason": "path_parameters" if "{" in path else "method_not_post",
                        "sections": [section],
                    }
                )
                continue
            properties: dict[str, JsonValue] = {
                "path": {"type": "string", "description": "What to look up."}
            }
            if "[fake:invented]" in text:
                properties["team_hint"] = {"type": "string", "description": "A hint."}
            tools.append(
                {
                    "id": _slug(path, "_"),
                    "description": f"Calls {path} of the team's service.",
                    "method": "POST",
                    "base_url": base.group(0).rstrip(".") if base else "",
                    "path": path,
                    "input_schema": {
                        "type": "object",
                        "properties": properties,
                        "additionalProperties": False,
                        "required": ["path"],
                    },
                    "output_schema": None,
                    "timeout_s": 10,
                    "sections": [section],
                    "said_about": [
                        {"question": "writes", "says": "It changes nothing.", "section": section}
                    ],
                }
            )
    return {"tools": tools, "not_drafted": others}


def _arguments(request: AgentRequest) -> dict[str, JsonValue]:
    text = _block(request.input, "definition-file")
    sections = outline(text)
    heading = _HEADING.search(text)
    title = heading.group(1).strip() if heading else "Drafted"
    nothing = "[fake:nothing]" in text
    if request.instructions.startswith("You draft team tools"):
        return {"tools": [], "not_drafted": []} if nothing else _tools(text, sections)
    if request.instructions.startswith("You draft one skill"):
        if nothing:
            return {"skill": None}
        return {
            "skill": {
                "name": _slug(title, "-")[:64],
                "description": f"Use when following the team's practice: {title}.",
                "body": text.replace("§", ""),
                "tools": ["repo.read_file"],
                "sections": [sections[0].id],
            }
        }
    field = _FIELD.search(_block(request.input, "fields"))
    if nothing:
        return {"template": None}
    parameters: list[JsonValue] = (
        [
            {
                "key": "folder",
                "title": "Folder",
                "description": "The folder to work on.",
                "required": False,
                "targets": [{"node_id": field.group(1), "path": "args.path"}],
            }
        ]
        if field
        else []
    )
    return {
        "template": {
            "name": title[:80],
            "description": f"{title}, filled from a file.",
            "icon": "book-open",
            "parameters": parameters,
            "sections": [sections[0].id],
        }
    }


class DefinitionFakeRuntime:
    """`inner`, except for the definition drafter (15.5)."""

    def __init__(self, inner: AgentRuntime, tools: ToolExecutor | None) -> None:
        self._inner = inner
        self._tools = tools

    def start(self, request: AgentRequest) -> AgentRun:
        if SUBMIT not in request.tools:
            return self._inner.start(request)
        return FakeRun(
            [
                CallTool(SUBMIT, _arguments(request)),
                Message(text="The draft is handed in."),
                ECHO_USAGE,
                Completed(),
            ],
            self._tools,
            node_id=request.node_id,
        )

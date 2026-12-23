"""The checks of a definition drafted from a file (15.5)."""

from dataclasses import dataclass
from typing import Any

import pytest

from agentic_engine.definition_drafts import (
    MAX_TOOL_DRAFTS,
    DraftedSkill,
    DraftedTemplate,
    DraftedTool,
    ToolSetSubmission,
    check_skill,
    check_template,
    check_tools,
    compose_skill_md,
    fields_not_in_file,
    match_connection,
    settle_tools,
)
from agentic_engine.templates.parameters_cases import template_parameter_cases
from agentic_runtime.skills import parse_skill_md

FILE = """# Team service

Base URL: http://tools.internal:8765

## Find the owner

`POST /owner` takes `{"module": "name"}` and answers `{"team": "x"}`.

## Add a note

`POST /notes` with `text`.

## Received

`GET /received` lists the calls. `GET /users/{id}` shows one.
"""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"module": {"type": "string"}},
    "required": ["module"],
}


def tool(**over: Any) -> DraftedTool:
    values: dict[str, Any] = {
        "id": "owner_of",
        "description": "Who owns a module.",
        "method": "POST",
        "base_url": "http://tools.internal:8765",
        "path": "/owner",
        "input_schema": SCHEMA,
        "sections": ["§1.1"],
    }
    values.update(over)
    return DraftedTool.model_validate(values)


def codes(*tools: DraftedTool, **over: Any) -> list[str]:
    submission = ToolSetSubmission(tools=list(tools), **over)
    return [i.code for i in check_tools(submission, FILE, "team.md")]


def test_a_tool_of_the_file_passes() -> None:
    assert codes(tool()) == []


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"sections": []}, "missing_citation"),
        ({"sections": ["§9"]}, "unknown_section"),
        ({"path": "/ownership"}, "path_not_in_file"),
        ({"path": "/own"}, "path_not_in_file"),
        ({"method": "GET"}, "method_not_post"),
        ({"path": "/users/{id}"}, "path_parameters"),
        ({"path": "/users/:id"}, "path_parameters"),
        ({"path": "/owner?x=1"}, "path_parameters"),
        ({"path": "owner"}, "path_invalid"),
        ({"base_url": "http://evil.test"}, "base_url_not_in_file"),
        ({"base_url": "http://tools.internal:876"}, "base_url_not_in_file"),
        ({"base_url": "tools.internal"}, "base_url_invalid"),
        ({"input_schema": {"type": "array"}}, "input_schema_invalid"),
        ({"output_schema": {"type": "object", "properties": 1}}, "output_schema_invalid"),
        (
            {"input_schema": {"type": "object", "properties": {"a": {"type": "string", "},": 1}}}},
            "unknown_keyword",
        ),
        ({"id": "Owner-Of"}, "id_invalid"),
        ({"description": "x" * 1025}, "description_invalid"),
        ({"description": "Who owns a module (§1.1)."}, "citation_in_text"),
        ({"timeout_s": 61}, "timeout_invalid"),
        (
            {"said_about": [{"question": "writes", "says": "reads only", "section": "§7"}]},
            "unknown_section",
        ),
    ],
)
def test_each_problem_of_a_tool_has_its_code(over: dict[str, Any], code: str) -> None:
    assert code in codes(tool(**over))


def test_two_tools_with_one_id_are_refused() -> None:
    assert codes(tool(), tool(path="/notes", sections=["§1.2"])) == ["duplicate_id"]


def test_more_than_the_limit_is_refused_and_moved_when_settled() -> None:
    many = [tool(id=f"t{i}") for i in range(MAX_TOOL_DRAFTS + 1)]
    submission = ToolSetSubmission(tools=many)
    issues = check_tools(submission, FILE)
    assert [i.code for i in issues] == ["over_limit"]
    result = settle_tools(submission, issues, FILE)
    assert len(result.tools) == MAX_TOOL_DRAFTS
    assert [n.reason for n in result.not_drafted] == ["over_limit"]


def test_settling_keeps_the_valid_tools_and_lists_the_others() -> None:
    submission = ToolSetSubmission(
        tools=[
            tool(),
            tool(id="get_received", method="GET", path="/received", sections=["§1.3"]),
            tool(id="ghost", path="/ghost"),
        ]
    )
    result = settle_tools(submission, check_tools(submission, FILE), FILE)
    assert [t.id for t in result.tools] == ["owner_of"]
    assert [(n.title, n.reason) for n in result.not_drafted] == [
        ("get_received", "method_not_post")
    ]
    assert [(r.id, [p.code for p in r.problems]) for r in result.rejected] == [
        ("ghost", ["path_not_in_file"])
    ]


def test_fields_the_file_never_writes() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "module": {"type": "string"},
            "urgency": {"type": "string"},
            "items": {
                "type": "array",
                "items": {"type": "object", "properties": {"nope": {"type": "string"}}},
            },
        },
    }
    assert fields_not_in_file(schema, FILE) == ["urgency", "items", "items.nope"]


@dataclass
class Connection:
    connection_id: str
    base_url: str
    kind: str = "http"


def test_a_connection_is_matched_at_a_path_boundary_and_the_longest_wins() -> None:
    connections = [
        Connection("root", "https://api.example.com"),
        Connection("v1", "https://api.example.com/v1/"),
        Connection("mcp", "https://api.example.com/v1/refunds", kind="mcp"),
    ]
    found = match_connection("https://API.example.com:443/v1", "/refunds", connections)
    assert found is not None
    assert (found[0].connection_id, found[1]) == ("v1", "/refunds")
    prefixed = match_connection("https://api.example.com", "/v2/refunds", connections)
    assert prefixed is not None
    assert (prefixed[0].connection_id, prefixed[1]) == ("root", "/v2/refunds")


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.example.com.evil.test",
        "https://api.example.com@evil.test",
        "http://api.example.com",
        "https://api.example.com:8443",
        "",
    ],
)
def test_a_look_alike_host_matches_no_connection(base_url: str) -> None:
    connections = [Connection("root", "https://api.example.com")]
    assert match_connection(base_url, "/refunds", connections) is None


def test_a_path_prefix_that_is_only_a_string_prefix_does_not_match() -> None:
    connections = [Connection("v1", "https://api.example.com/v1")]
    assert match_connection("https://api.example.com", "/v10/refunds", connections) is None


GUIDE = "# ADRs\n\n## When\n\nWrite an ADR for a decision that is hard to undo.\n"


def skill(**over: Any) -> DraftedSkill:
    values: dict[str, Any] = {
        "name": "write-an-adr",
        "description": "Use when asked to record a decision: it's short.",
        "body": "1. Read the code.\n2. Write the ADR.",
        "tools": ["repo.read_file"],
        "sections": ["§1.1"],
    }
    values.update(over)
    return DraftedSkill.model_validate(values)


def test_a_drafted_skill_passes_the_parser_the_import_uses() -> None:
    assert check_skill(skill(), GUIDE) == []
    drafted = skill()
    parsed = parse_skill_md(compose_skill_md(drafted.name, drafted.description, drafted.body))
    assert (parsed.name, parsed.description) == (drafted.name, drafted.description)


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"name": "Write An ADR"}, "skill_name_invalid"),
        ({"description": " "}, "skill_description_missing"),
        ({"body": "x" * 32_001}, "skill_too_large"),
        ({"body": "  "}, "skill_md_invalid"),
        ({"tools": ["github.open_pr"]}, "unknown_tool"),
        ({"sections": ["§4"]}, "unknown_section"),
        ({"body": "Follow §1.1."}, "citation_in_text"),
    ],
)
def test_each_problem_of_a_skill_has_its_code(over: dict[str, Any], code: str) -> None:
    assert code in [i.code for i in check_skill(skill(**over), GUIDE)]


def template(**over: Any) -> DraftedTemplate:
    values: dict[str, Any] = {
        "name": "Docs for a folder",
        "description": "Documents a folder.",
        "icon": "book-open",
        "parameters": [
            {
                "key": "folder",
                "title": "Folder",
                "targets": [{"node_id": "lint", "path": "args.path"}],
            }
        ],
        "sections": ["§1.1"],
    }
    values.update(over)
    return DraftedTemplate.model_validate(values)


SPEC = template_parameter_cases()["spec"]


def test_a_template_binding_a_bindable_field_passes() -> None:
    assert check_template(template(), SPEC, GUIDE) == []


@pytest.mark.parametrize(
    ("over", "code"),
    [
        (
            {
                "parameters": [
                    {"key": "x", "title": "X", "targets": [{"node_id": "writer", "path": "tools"}]}
                ]
            },
            "parameter_path_not_allowed",
        ),
        ({"name": " "}, "name_invalid"),
        ({"description": "x" * 501}, "description_invalid"),
        ({"icon": "skull"}, "unknown_icon"),
    ],
)
def test_each_problem_of_a_template_has_its_code(over: dict[str, Any], code: str) -> None:
    assert code in [i.code for i in check_template(template(**over), SPEC, GUIDE)]

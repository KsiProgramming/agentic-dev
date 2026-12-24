"""The `definitions.submit` tool (15.5): rounds, what is kept, and what the agent is told."""

import json
from typing import Any

from mcp import Client

from agentic_engine.definition_drafts import DefinitionKind
from agentic_engine.templates.parameters_cases import template_parameter_cases
from agentic_tools.definitions import (
    DefinitionSession,
    build_definitions_server,
    open_definitions_tools,
)

FILE = (
    "# Service\n\nBase URL: https://api.example.com\n\n## Owner\n\n`POST /owner` with `module`.\n"
)

GOOD: dict[str, Any] = {
    "id": "find_owner",
    "description": "Finds the owning team.",
    "method": "POST",
    "base_url": "https://api.example.com",
    "path": "/owner",
    "input_schema": {"type": "object", "properties": {"module": {"type": "string"}}},
    "output_schema": None,
    "timeout_s": 10,
    "sections": ["§1.1"],
    "said_about": [],
}


async def submit(client: Client, **arguments: Any) -> tuple[bool, dict[str, Any] | str]:
    result = await client.call_tool("submit", arguments)
    text = result.content[0].text  # pyright: ignore[reportAttributeAccessIssue, reportUnknownVariableType, reportUnknownMemberType]
    assert isinstance(text, str)
    return result.is_error, text if result.is_error else json.loads(text)


async def test_it_is_the_one_tool_and_its_description_says_the_fields() -> None:
    for kind in ("tool", "skill", "template"):
        async with Client(build_definitions_server(DefinitionSession(kind, FILE))) as client:
            listed = (await client.list_tools()).tools
            assert [t.name for t in listed] == ["submit"]
            described = listed[0].description or ""
            field = {"tool": "`said_about`", "skill": "`body`", "template": "`parameters`"}[kind]
            assert field in described
            assert listed[0].input_schema["additionalProperties"] is False


async def test_the_executor_offers_definitions_submit() -> None:
    async with open_definitions_tools(DefinitionSession("tool", FILE)) as tools:
        assert [t.name for t in tools.definitions()] == ["definitions.submit"]


async def test_a_valid_submission_closes_the_draft() -> None:
    session = DefinitionSession("tool", FILE)
    async with Client(build_definitions_server(session)) as client:
        failed, answer = await submit(client, tools=[GOOD], not_drafted=[])
        assert not failed and isinstance(answer, dict) and answer["valid"]
        failed, refusal = await submit(client, tools=[GOOD], not_drafted=[])
        assert failed and "accepted" in str(refusal)
    assert session.closed == "valid"
    assert session.outcome() == "ready"
    assert [t["id"] for t in session.result["tools"]] == ["find_owner"]  # type: ignore[index, union-attr]


async def test_a_malformed_submission_states_the_fields_and_the_fourth_is_refused() -> None:
    session = DefinitionSession("tool", FILE)
    async with Client(build_definitions_server(session)) as client:
        for number in (1, 2, 3):
            failed, answer = await submit(client, tools=[{"name": "x"}], not_drafted=[])
            assert not failed and isinstance(answer, dict)
            assert answer["round"] == number
            assert "`input_schema`" in answer["fields"]
            assert {p["code"] for p in answer["problems"]} == {"schema"}
        failed, refusal = await submit(client, tools=[GOOD], not_drafted=[])
        assert failed and "3 rounds" in str(refusal)
    assert session.closed == "invalid"
    assert session.outcome() == "not_valid"


async def test_after_three_rounds_the_valid_tools_are_kept() -> None:
    session = DefinitionSession("tool", FILE)
    bad = {**GOOD, "id": "ghost", "path": "/ghost"}
    async with Client(build_definitions_server(session)) as client:
        answers = [await submit(client, tools=[GOOD, bad], not_drafted=[]) for _ in range(3)]
    last = answers[-1][1]
    assert isinstance(last, dict) and last["rounds_left"] == 0
    assert session.closed == "invalid"
    assert session.outcome() == "ready"
    assert session.result is not None
    assert [t["id"] for t in session.result["tools"]] == ["find_owner"]  # type: ignore[index, union-attr]
    assert [r["id"] for r in session.result["rejected"]] == ["ghost"]  # type: ignore[index, union-attr]


async def test_nothing_in_the_file_is_nothing_found() -> None:
    cases: list[tuple[DefinitionKind, dict[str, Any]]] = [
        ("tool", {"tools": [], "not_drafted": []}),
        ("skill", {"skill": None}),
        ("template", {"template": None}),
    ]
    for kind, arguments in cases:
        session = DefinitionSession(kind, FILE)
        async with Client(build_definitions_server(session)) as client:
            await submit(client, **arguments)
        assert session.outcome() == "nothing_found"


async def test_a_template_is_checked_against_the_workflow() -> None:
    session = DefinitionSession("template", FILE, spec=template_parameter_cases()["spec"])
    bad = {
        "name": "Flow",
        "description": "Docs",
        "icon": "book-open",
        "parameters": [
            {"key": "x", "title": "X", "targets": [{"node_id": "writer", "path": "tools"}]}
        ],
        "sections": ["§1"],
    }
    async with Client(build_definitions_server(session)) as client:
        _, answer = await submit(client, template=bad)
        assert isinstance(answer, dict)
        assert "parameter_path_not_allowed" in [p["code"] for p in answer["problems"]]
        _, answer = await submit(client, template={**bad, "parameters": []})
        assert isinstance(answer, dict) and answer["valid"]
    assert session.outcome() == "ready"


async def test_one_tool_with_a_missing_field_does_not_lose_the_others() -> None:
    session = DefinitionSession("tool", FILE)
    broken = {k: v for k, v in GOOD.items() if k != "method"} | {"id": "no_method"}
    answer: dict[str, Any] | str = ""
    async with Client(build_definitions_server(session)) as client:
        for _ in range(3):
            _, answer = await submit(client, tools=[broken, GOOD], not_drafted=[])
    assert isinstance(answer, dict)
    assert [(p["item"], p["field"]) for p in answer["problems"]] == [("tools[0]", "method")]
    assert "`method`" in answer["fields"]
    assert session.outcome() == "ready" and session.result is not None
    assert [t["id"] for t in session.result["tools"]] == ["find_owner"]  # type: ignore[index, union-attr]
    assert [t["id"] for t in session.result["rejected"]] == ["no_method"]  # type: ignore[index, union-attr]


async def test_a_problem_names_the_tool_as_the_agent_sent_it() -> None:
    session = DefinitionSession("tool", FILE)
    broken = {"id": "x"}
    wrong = GOOD | {"path": "/nope"}
    async with Client(build_definitions_server(session)) as client:
        _, answer = await submit(client, tools=[broken, wrong], not_drafted=[])
    assert isinstance(answer, dict)
    assert ("tools[1]", "path_not_in_file") in [(p["item"], p["code"]) for p in answer["problems"]]


async def test_what_the_database_cannot_hold_is_dropped() -> None:
    session = DefinitionSession("tool", FILE)
    odd = GOOD | {"description": "Finds\x00 the team\ud800."}
    async with Client(build_definitions_server(session)) as client:
        await submit(client, tools=[odd], not_drafted=[])
    assert session.result is not None
    assert session.result["tools"][0]["description"] == "Finds the team?."  # type: ignore[index, call-overload]


async def test_a_submission_cannot_answer_a_safety_question() -> None:
    session = DefinitionSession("tool", FILE)
    async with Client(build_definitions_server(session)) as client:
        _, answer = await submit(client, tools=[GOOD | {"writes": False}], not_drafted=[])
    assert isinstance(answer, dict) and not answer["valid"]
    assert session.result is not None and session.result["tools"] == []

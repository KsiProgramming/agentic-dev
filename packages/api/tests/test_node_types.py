from httpx import ASGITransport, AsyncClient

from agentic_api import create_app
from agentic_engine.nodes import NODE_MANIFESTS


async def test_lists_the_node_manifests_in_palette_order() -> None:
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/node-types")

    assert response.status_code == 200
    body = response.json()
    assert [m["kind"] for m in body] == [m.kind for m in NODE_MANIFESTS]
    agent = body[0]
    assert (agent["label"], agent["category"], agent["icon"]) == ("Agent", "step", "bot")
    assert {"role", "instructions"} <= set(agent["parameters"]["properties"])
    assert "id" not in agent["parameters"]["properties"]
    assert agent["default"] == {
        "type": "agent",
        "id": "agent",
        "role": "Agent",
        "instructions": "Describe what this agent does.",
        "tools": [],
        "reads": [],
    }
    reduce = body[-1]
    assert reduce["default"]["from"] == "parallel"
    assert reduce["fill"] == {"from": "previous_step"}
    router = next(m for m in body if m["kind"] == "router")
    assert router["slots"] == ["routes[].then", "default"]
    assert router["ui"]["routes"]["ui:options"]["addable"] is False


async def test_parameters_are_ready_for_the_side_panel() -> None:
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        agent = (await client.get("/node-types")).json()[0]

    provider = agent["parameters"]["properties"]["provider"]
    assert "anyOf" not in provider and provider["enum"] == ["claude", "copilot"]
    assert "github.openPR" not in agent["parameters"]["properties"]["tools"]["items"]["enum"]
    assert agent["ui"]["instructions"] == {"ui:widget": "textarea"}


async def test_the_tools_a_kind_may_be_granted_carry_their_legs() -> None:
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = (await client.get("/node-types")).json()

    by_kind = {m["kind"]: m for m in body}
    agent = {t["name"]: t for t in by_kind["agent"]["tools"]}
    assert [t["name"] for t in by_kind["agent"]["tools"]] == sorted(agent)
    assert (agent["jira.getIssue"]["reads_private"], agent["jira.getIssue"]["reads_untrusted"]) == (
        True,
        True,
    )
    assert agent["jira.listTransitions"]["reads_untrusted"] is False
    assert "jira.comment" not in agent  # only a tool node may send out
    tool = {t["name"]: t for t in by_kind["tool"]["tools"]}
    assert tool["jira.comment"]["sends_out"] is True
    assert tool["build.restore"]["exempt"]
    assert {t["name"] for t in by_kind["orchestrator"]["tools"]} == {
        "repo.list_files",
        "repo.read_file",
        "repo.search",
        "repo.list_modules",
        "repo.diff",
        "repo.profile",
    }
    assert by_kind["gate"]["tools"] == []
    assert by_kind["sequence"]["tools"] == []

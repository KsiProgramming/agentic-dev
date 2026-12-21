"""The tool schema cases (15.7, `schemas/fixtures/tool-schemas.json`) that the web's field builder
reads too: every verdict is the server's, and the builder only opens schemas the server accepts."""

import json
from pathlib import Path

from agentic_engine.ports import schema_problem
from agentic_engine.tool_schema_cases import tool_schema_cases

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "tool-schemas.json"


def test_the_fixture_is_not_stale() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert on_disk == tool_schema_cases(), "run `uv run python scripts/export_workflow_schema.py`"


def test_each_verdict_is_what_the_port_check_says() -> None:
    for case in json.loads(FIXTURE.read_text(encoding="utf-8")):
        assert case["problem"] == schema_problem(case["schema"]), case["name"]


def test_the_builder_opens_only_schemas_the_server_accepts() -> None:
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert any(c["editable"] for c in cases) and any(c["problem"] for c in cases)
    for case in cases:
        if case["editable"]:
            assert case["problem"] is None, case["name"]

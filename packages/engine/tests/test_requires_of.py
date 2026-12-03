"""`requires_of` against the cases the web's `workflowRequires` also runs
(`schemas/fixtures/workflow-requires.json`)."""

import json
from pathlib import Path
from typing import Any, cast

import pytest

from agentic_engine.spec import parse_spec
from agentic_engine.templates.requires import requires_of

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "workflow-requires.json"
CASES = cast(list[dict[str, Any]], json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"])


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_connections_a_spec_needs(case: dict[str, Any]) -> None:
    spec = parse_spec({"spec_version": "0", "id": "x", "name": "X", "root": case["root"]})
    assert requires_of(spec) == case["requires"]

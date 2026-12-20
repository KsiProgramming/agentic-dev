"""Tool manifests (13.9): every platform tool declares its legs of the lethal trifecta."""

import pytest

from agentic_engine.nodes import AGENT_TOOLS
from agentic_engine.spec import OUTWARD_WRITE_TOOLS, PLATFORM_TOOLS
from agentic_engine.tool_manifests import TOOL_MANIFESTS, legs, tool_manifest


def test_every_platform_tool_has_exactly_one_manifest() -> None:
    assert set(TOOL_MANIFESTS) == set(PLATFORM_TOOLS)
    assert all(name == manifest.name for name, manifest in TOOL_MANIFESTS.items())


def test_every_outward_write_sends_out_and_is_not_exempt() -> None:
    for name in OUTWARD_WRITE_TOOLS:
        manifest = TOOL_MANIFESTS[name]
        assert manifest.sends_out
        assert manifest.exempt is None


def test_no_tool_that_sends_out_is_an_agent_tool() -> None:
    sending = {name for name, manifest in TOOL_MANIFESTS.items() if manifest.sends_out}

    assert not sending & set(AGENT_TOOLS)


def test_exempt_goes_only_with_sends_out() -> None:
    for manifest in TOOL_MANIFESTS.values():
        assert manifest.exempt is None or manifest.sends_out


def test_build_egress_is_declared_and_exempt() -> None:
    for name in ("build.restore", "build.test"):
        manifest = TOOL_MANIFESTS[name]
        assert manifest.sends_out
        assert manifest.exempt and "allowlist" in manifest.exempt


@pytest.mark.parametrize(
    ("name", "private", "untrusted"),
    [
        ("repo.read_file", True, True),
        ("jira.getIssue", True, True),
        ("jira.listTransitions", True, False),
        ("artifacts.read", False, False),
        ("repo.write_file", False, False),
    ],
)
def test_the_legs_of_the_reading_tools(name: str, private: bool, untrusted: bool) -> None:
    manifest = tool_manifest(name)

    assert manifest is not None
    assert (manifest.reads_private, manifest.reads_untrusted) == (private, untrusted)


def test_legs_is_the_union_with_the_tools_behind_each_leg() -> None:
    found = legs(["jira.getIssue", "repo.read_file", "jira.comment"], "'a'")

    assert found.private == [("jira.getIssue", "'a'"), ("repo.read_file", "'a'")]
    assert [name for name, _ in found.untrusted] == ["jira.getIssue", "repo.read_file"]
    assert [name for name, _ in found.sends_out] == ["jira.comment"]
    assert not legs(["build.test"]).sends_out  # exempt: its egress does not count


def test_an_unknown_tool_adds_no_leg() -> None:
    assert not legs(["nope.tool"]).private
    assert tool_manifest("nope.tool") is None


def test_the_run_record_push_is_an_engine_write_no_spec_can_name() -> None:
    from agentic_engine.spec import RECORD_TOOLS
    from agentic_engine.tool_manifests import ENGINE_MANIFESTS

    assert set(ENGINE_MANIFESTS) == RECORD_TOOLS
    assert not RECORD_TOOLS & PLATFORM_TOOLS
    manifest = tool_manifest("github.pushRunRecord")
    assert manifest is not None and manifest.sends_out and manifest.exempt is None

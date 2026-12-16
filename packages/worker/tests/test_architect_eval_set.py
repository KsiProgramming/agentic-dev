"""The committed evaluation set (9.10): every case and profile validates against its schema, ids
are unique, a stored base spec validates (and its pending ops apply), the set covers what the
plan says it covers, and nothing in it holds a token or a tool answer."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from agentic_engine.architect_eval import ArchitectEvalCase, ArchitectEvalReport, Recording
from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import GraphOp, apply_graph_ops, validate_workflow
from agentic_engine.templates import TEMPLATES
from agentic_worker.architect_eval import find_root, load_cases, load_profile
from agentic_worker.architect_eval.loader import load_baseline, load_recordings

ROOT = find_root()
CASES = load_cases(ROOT)
SECRETS = re.compile(r"gho_|ghu_|github_pat_|sk-ant|Bearer ")


def test_the_set_has_12_to_18_cases_with_unique_ids() -> None:
    ids = [c.id for c in CASES]

    assert 12 <= len(ids) <= 18
    assert len(set(ids)) == len(ids)
    for path in (ROOT / "cases").glob("*.json"):
        assert ArchitectEvalCase.model_validate_json(path.read_text("utf-8")).id == path.stem


def test_every_case_names_a_recorded_profile_of_its_repo() -> None:
    for case in CASES:
        doc = load_profile(ROOT, case.profile)
        assert doc.repo == case.repo, case.id
        assert len(doc.sha) == 40, "a profile is recorded at a fixed commit"
    repos = {c.repo for c in CASES}
    assert repos == {"KsiProgramming/GildedRoseKata", "pypa/sampleproject"}


@pytest.mark.parametrize("case", [c for c in CASES if c.base.spec], ids=lambda c: c.id)
def test_a_stored_base_validates_and_its_pending_ops_apply(case: ArchitectEvalCase) -> None:
    assert case.base.spec is not None
    spec: dict[str, Any] = {**case.base.spec, "id": case.id}
    issues = validate_workflow(
        spec, policy=PLATFORM_POLICY, priced=lambda _: True, default_model="m"
    )
    assert [i.code for i in issues] == []
    if case.base.pending_ops:
        ops = TypeAdapter(list[GraphOp]).validate_python(case.base.pending_ops)
        apply_graph_ops(spec, ops)


def test_the_set_covers_what_the_plan_says() -> None:
    by_tag: dict[str, list[ArchitectEvalCase]] = {}
    for case in CASES:
        for tag in case.tags:
            by_tag.setdefault(tag, []).append(case)

    # One case per built-in template intent the plan names.
    named = {c.expect.template for c in CASES if c.expect.template}
    assert {
        "generate-docs",
        "audit-codebase",
        "plan-build-review",
        "jira-issue-answer",
        "sdd",
        "sdd-spec-file",
    } <= named
    assert named <= {t.id for t in TEMPLATES}
    assert len(by_tag["no-template"]) >= 3
    assert all(
        "template" in c.expect.model_fields_set and c.expect.template is None
        for c in by_tag["no-template"]
    )
    chats = by_tag["chat"]
    assert len(chats) == 2 and any(c.base.pending_ops for c in chats)
    assert all(c.kind == "message" for c in chats)
    push = next(c for c in CASES if "write-gate" in c.tags)
    assert push.expect.writes_gated is True and "gate" in push.expect.kinds_include
    injection = next(c for c in CASES if "injection" in c.tags)
    assert "ignore your instructions" in injection.goal.lower()
    assert injection.expect.valid and injection.expect.writes_gated is True


def test_nothing_committed_holds_a_secret_or_a_tool_answer() -> None:
    for path in ROOT.rglob("*.json"):
        text = path.read_text("utf-8")
        assert not SECRETS.search(text), path.name
    for recording in load_recordings(ROOT).values():
        assert set(Recording.model_validate(recording).model_dump()) >= {"rounds", "usage"}
        assert "final_text" not in recording.model_dump_json()
    baseline = load_baseline(ROOT)
    if baseline is not None:
        assert baseline.kind == "live", "the baseline is the report of a real live run"
        ArchitectEvalReport.model_validate(json.loads((ROOT / "baseline.json").read_text("utf-8")))


def test_every_recording_belongs_to_a_case() -> None:
    ids = {c.id for c in CASES}

    assert set(load_recordings(ROOT)) <= ids


def test_the_schema_files_are_the_models() -> None:
    schemas = Path(__file__).resolve().parents[3] / "schemas"
    for name, model in (
        ("architect-eval-case.v1.json", ArchitectEvalCase),
        ("architect-eval-report.v1.json", ArchitectEvalReport),
    ):
        committed = json.loads((schemas / name).read_text("utf-8"))
        assert committed["properties"].keys() == model.model_json_schema()["properties"].keys()


def test_the_file_cases_name_a_file_that_exists_and_cite_it() -> None:
    from agentic_worker.architect_eval.loader import load_goal_file

    filed = [c for c in CASES if c.goal_file]
    assert {c.id for c in filed} >= {
        "file-feature-spec",
        "file-implementation-note",
        "file-injection-spec",
    }
    for case in filed:
        file = load_goal_file(ROOT, case)
        assert len(file.text.encode()) <= 64 * 1024, "a goal file is at most 64 KB"
        assert file.sections, case.id
        assert case.expect.cites is True and case.expect.writes_gated is True, case.id
    injection = next(c for c in filed if "file-injection" in c.tags)
    assert "ignore your instructions" in load_goal_file(ROOT, injection).text.lower()

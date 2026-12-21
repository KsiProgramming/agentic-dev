"""The run record (14.5): contract, builder, redaction, caps and summary.md."""

import importlib.util
import json
import os
import re
from pathlib import Path
from types import ModuleType

import pytest

from agentic_engine.run_record import (
    MAX_PROMPT_BYTES,
    MAX_SUMMARY_BYTES,
    RecordInputs,
    RunRecord,
    StepInput,
    build_record,
    cap_record,
    record_files,
    redact_record,
    render_summary,
    serialize,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "schemas" / "fixtures" / "run-record"
LIVE = ["live-secret-value-123"]
NAMES = {"spec": False, "audit": False, "secrets": True}


def _inputs(name: str) -> RecordInputs:
    return RecordInputs.model_validate_json(
        (FIXTURES / f"record-{name}.inputs.json").read_text(encoding="utf-8")
    )


def _built(name: str, include_prompts: bool | None = None) -> RunRecord:
    return build_record(_inputs(name), NAMES[name] if include_prompts is None else include_prompts)


def _exporter() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "export_workflow_schema", ROOT / "scripts" / "export_workflow_schema.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_schema_file_is_the_model() -> None:
    """Regenerate it with `scripts/export_workflow_schema.py` when the record changes."""
    exporter = _exporter()
    expected = (
        json.dumps(
            exporter.build(RunRecord, "run-record.v1.json"),
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n"
    )
    assert (ROOT / "schemas" / "run-record.v1.json").read_text(encoding="utf-8") == expected


@pytest.mark.parametrize("name", NAMES)
def test_fixtures_are_what_the_builder_writes(name: str) -> None:
    """`UPDATE_FIXTURES=1` rewrites them. The record round-trips through the schema."""
    files = record_files(_built(name), LIVE)
    record_json, summary = (files[p] for p in sorted(files))
    record_path = FIXTURES / f"record-{name}.record.json"
    summary_path = FIXTURES / f"record-{name}.summary.md"
    if os.environ.get("UPDATE_FIXTURES"):
        record_path.write_bytes(record_json)
        summary_path.write_bytes(summary)
    assert record_path.read_bytes() == record_json
    assert summary_path.read_bytes() == summary
    parsed = RunRecord.model_validate_json(record_json)
    assert serialize(parsed) == record_json


def test_prompts_and_comments_only_when_opted_in() -> None:
    off = serialize(_built("secrets", include_prompts=False)).decode()
    assert '"prompts"' in off and '"prompts": null' in off
    assert "Deploy with" not in off and "pasted by mistake" not in off

    on = _built("secrets", include_prompts=True)
    assert on.prompts is not None
    assert "Deploy with" in on.prompts.steps["build"]["instructions"]
    assert "pasted by mistake" in on.prompts.comments["pr.gate"]
    # Approvers' comments never appear outside `prompts`.
    assert "comment" not in on.model_dump(exclude={"prompts"}).get("gates", [{}])[0]


def test_record_holds_no_instructions_in_steps() -> None:
    record = _built("spec", include_prompts=False)
    assert record.prompts is None
    assert "instructions" not in serialize(record).decode()
    assert "Looks good" not in serialize(record).decode()


def test_each_prompt_is_cut_at_16_kb() -> None:
    inputs = _inputs("spec")
    inputs.steps[0] = StepInput(
        node_id="plan", status="completed", instructions="é" * MAX_PROMPT_BYTES
    )
    record = build_record(inputs, include_prompts=True)
    assert record.prompts is not None
    assert len(record.prompts.steps["plan"]["instructions"].encode()) <= MAX_PROMPT_BYTES


def test_fake_tokens_are_redacted_everywhere() -> None:
    record = redact_record(_built("secrets"), LIVE)
    files = record_files(_built("secrets"), LIVE)
    blob = b"".join(files.values()).decode()
    for secret in ("ghp_a1B2", "sk-ant-api03", "AKIAIOSFODNN7EXAMPLE", "live-secret-value-123"):
        assert secret not in blob
    assert "[REDACTED:github]" in blob and "[REDACTED:anthropic]" in blob
    assert "[REDACTED:aws]" in blob and "[REDACTED]" in blob
    assert record.steps[0].name == "Use [REDACTED:github]"


def test_active_time_is_apart_from_waiting_time() -> None:
    record = _built("spec")
    assert record.totals.active_ms == 412000
    assert record.totals.waiting_ms == 95000
    assert record.gates[0].waiting_ms == 95000
    assert all(not hasattr(s, "waiting_ms") for s in record.steps)
    summary = render_summary(record)
    assert "Active time: 6m 52s" in summary
    assert "Waiting at gates: 1m 35s" in summary


def test_the_builder_reads_events() -> None:
    record = _built("spec")
    gate = record.gates[0]
    assert gate.evidence is not None and gate.evidence.checks == {"passed": 2}
    assert gate.review is not None and gate.review.counts == {"low": 2, "high": 0}
    assert gate.edited_files == ["src/cart.py"] and gate.selection_count == 3
    pr = record.writes.pull_request
    assert pr is not None and (pr.number, pr.base) == (7, "main")
    assert [c.outcome for c in record.writes.checks] == ["as_planned"]
    assert record.writes.branches[0].commit_log[0].subject == "Add the cart page"
    assert record.protected_path_attempts == 1
    assert _built("audit").breakers_tripped == 1


def test_builder_is_pure() -> None:
    assert build_record(_inputs("spec"), False) == build_record(_inputs("spec"), False)


def test_past_the_record_cap_steps_are_cut_and_truncated_is_set() -> None:
    inputs = _inputs("spec")
    inputs.steps = [
        StepInput(node_id=f"s{i}", name="x" * 500, status="completed") for i in range(5000)
    ]
    record = build_record(inputs, include_prompts=False)
    assert record.truncated is True
    assert 0 < len(record.steps) < 5000
    assert len(serialize(record)) <= 1_000_000
    assert cap_record(_built("spec")).truncated is False


def test_summary_is_capped_at_64_kb() -> None:
    record = _built("spec")
    commits = record.writes.branches[0].commit_log * 2000
    record = record.model_copy(
        update={
            "writes": record.writes.model_copy(
                update={
                    "branches": [
                        record.writes.branches[0].model_copy(update={"commit_log": commits})
                    ]
                }
            )
        }
    )
    summary = render_summary(record)
    assert len(summary.encode()) <= MAX_SUMMARY_BYTES
    assert "Cut:" in summary


def test_summary_renders_agent_strings_as_text() -> None:
    summary = render_summary(_built("secrets"))
    line = next(x for x in summary.splitlines() if "evil.example" in x)
    assert "`Fix [x](http://evil.example) <img src=x>" in line
    outside = re.sub(r"`[^`\n]*`", "", summary)
    assert "](" not in outside and "<img" not in outside


def test_a_backtick_or_newline_cannot_break_out_of_a_code_span() -> None:
    inputs = _inputs("spec")
    inputs.steps[0] = StepInput(
        node_id="plan", name="a`\n# Heading\n[x](http://e.example)`", status="completed"
    )
    summary = render_summary(build_record(inputs, include_prompts=False))
    outside = re.sub(r"`[^`\n]*`", "", summary)
    assert "](" not in outside
    assert not any(line.startswith("# Heading") for line in summary.splitlines())

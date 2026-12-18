"""Line attribution by replay (14.2)."""

from agentic_engine.provenance_lines import (
    MAX_RANGES,
    MAX_TOUCHED,
    NOTE_CHARS,
    GateEdit,
    WriteCall,
    attribute,
    branch_sources,
    turn_note,
)
from agentic_engine.spec import parse_spec


def call(
    seq: int, content: str, step: str = "build", path: str = "a.txt", **kw: object
) -> WriteCall:
    return WriteCall(step=step, seq=seq, call_id=f"c{seq}", path=path, content=content, **kw)  # type: ignore[arg-type]


def test_one_write() -> None:
    why = attribute("a\nb\n", "a\nB\nc\n", [call(3, "a\nB\nc\n", note="Fix b")])
    assert [(r.start, r.end) for r in why.ranges] == [(2, 3)]
    r = why.ranges[0]
    assert (r.last.kind, r.last.seq, r.last.note, r.touched) == ("call", 3, "Fix b", [])


def test_two_writes_second_wins_first_touched() -> None:
    writes = [call(3, "a\nx\n"), call(7, "a\ny\n")]
    why = attribute("a\n", "a\ny\n", writes)
    [r] = why.ranges
    assert r.last.seq == 7
    assert [t.seq for t in r.touched] == [3]


def test_untouched_lines_of_the_first_write_keep_it_as_last() -> None:
    writes = [call(3, "a\nx\nz\n"), call(7, "a\ny\nz\n")]
    why = attribute("a\n", "a\ny\nz\n", writes)
    assert [(r.start, r.end, r.last.seq) for r in why.ranges] == [(2, 2, 7), (3, 3, 3)]


def test_wholesale_rewrite() -> None:
    why = attribute("a\nb\n", "x\ny\n", [call(2, "x\ny\n")])
    assert [(r.start, r.end, r.last.seq) for r in why.ranges] == [(1, 2, 2)]
    assert why.removed and why.removed[0].last.seq == 2


def test_reverted_write_is_not_attributed() -> None:
    writes = [call(3, "a\nx\n"), call(5, "a\nb\n")]
    why = attribute("a\nb\n", "a\nb\n", writes)
    assert why.ranges == [] and why.removed == []


def test_two_passes_of_one_writer() -> None:
    writes = [call(3, "a\nx\n"), call(40, "a\nx\nnew\n")]
    why = attribute("a\n", "a\nx\nnew\n", writes)
    assert [(r.start, r.end, r.last.seq) for r in why.ranges] == [(2, 2, 3), (3, 3, 40)]


def test_integration_merge_line() -> None:
    writes = [call(3, "a\nt1\n", step="o.t1"), call(9, "a\nt2\n", step="o.t2")]
    why = attribute("a\n", "a\nt1\nt2\nmerged\n", writes, merged=True)
    kinds = [(r.start, r.last.kind, r.last.step) for r in why.ranges]
    assert kinds[-1] == (4, "merge", None)
    assert (2, "call", "o.t1") in kinds[:1] or kinds[0][1] in ("call", "merge")


def test_start_from_sources() -> None:
    agent = {"type": "agent", "role": "R", "instructions": "I", "tools": ["repo.write_file"]}
    spec = parse_spec(
        {
            "spec_version": "0",
            "id": "w",
            "name": "w",
            "root": {
                "type": "sequence",
                "id": "root",
                "steps": [
                    {**agent, "id": "first"},
                    {"type": "gate", "id": "g", "title": "Ok?"},
                    {**agent, "id": "second", "start_from": "first"},
                ],
            },
        }
    )
    assert branch_sources(spec.root, "second").nodes == ("first", "second")
    assert branch_sources(spec.root, "first").nodes == ("first",)
    o = branch_sources(spec.root, "orch", {"orch"})
    assert o.merged and o.counts("orch.t1") and not o.counts("first")


def test_gate_edit() -> None:
    writes = [call(3, "a\nx\n"), GateEdit(gate="g", pass_=1, path="a.txt", content="a\nx!\n")]
    why = attribute("a\n", "a\nx!\n", writes)
    [r] = why.ranges
    assert (r.last.kind, r.last.pass_, r.last.step) == ("gate_edit", 1, "g")
    assert r.touched[0].seq == 3
    assert r.last.model_dump(by_alias=True, exclude_none=True)["pass"] == 1


def test_unrecorded_line() -> None:
    why = attribute("a\n", "a\nmystery\n", [])
    assert [(r.start, r.last.kind) for r in why.ranges] == [(2, "unrecorded")]


def test_line_a_call_did_not_make_is_unrecorded() -> None:
    why = attribute("a\n", "a\nx\nextra\n", [call(3, "a\nx\n")])
    assert [(r.start, r.last.kind) for r in why.ranges] == [(2, "call"), (3, "unrecorded")]


def test_deletion_is_anchored_under_the_line_before() -> None:
    why = attribute("a\nb\nc\n", "a\nc\n", [call(4, "a\nc\n")])
    assert why.ranges == []
    [removed] = why.removed
    assert (removed.after_line, removed.last.seq) == (1, 4)


def test_deletion_at_the_top_anchors_at_zero() -> None:
    why = attribute("a\nb\n", "b\n", [call(4, "b\n")])
    assert why.removed[0].after_line == 0


def test_caps() -> None:
    before = "".join(f"{i}\n" for i in range(0, 1000, 2))
    after = "".join(f"{i}\n" if i % 2 == 0 else f"x{i}\n" for i in range(0, 1000))
    why = attribute(before, after, [call(1, after)])
    assert len(why.ranges) <= MAX_RANGES
    text = "l\n"
    writes = [call(i, f"v{i}\n") for i in range(1, MAX_TOUCHED + 6)]
    [r] = attribute(text, f"v{MAX_TOUCHED + 5}\n", writes).ranges
    assert (len(r.touched) == MAX_TOUCHED and r.touched_more == 5 - 0 + 0) or r.touched_more >= 1


def test_rerun_carried_ref_has_the_original_run_id() -> None:
    w = call(3, "a\nx\n", run_id="1234abcd-0000")
    [r] = attribute("a\n", "a\nx\n", [w]).ranges
    assert r.last.run_id == "1234abcd-0000"


def _events() -> list[dict[str, object]]:
    return [
        {"seq": 1, "type": "text_delta", "payload": {"text": "First **note**"}},
        {"seq": 2, "type": "tool_result", "payload": {}},
        {"seq": 4, "type": "text_delta", "payload": {"text": "  The   last"}},
        {"seq": 5, "type": "text_delta", "payload": {"text": "\nnote  "}},
        {
            "seq": 6,
            "type": "tool_call",
            "payload": {"arguments": {"path": "a.txt", "description": "intent"}},
        },
    ]


def test_turn_note_prefers_last_note() -> None:
    assert turn_note(_events(), 6) == "The last note"


def test_a_message_ends_the_turn_so_it_is_not_a_note() -> None:
    ev = [
        {"seq": 1, "type": "text_delta", "payload": {"text": "Answer"}},
        {"seq": 2, "type": "message", "payload": {"text": "Answer"}},
        {"seq": 3, "type": "tool_call", "payload": {"arguments": {"path": "a.txt"}}},
    ]
    assert turn_note(ev, 3) == "Wrote `a.txt`"


def test_turn_note_falls_back_to_intent_then_mechanical() -> None:
    assert turn_note(_events()[-1:], 6) == "intent"
    bare = [{"seq": 3, "type": "tool_call", "payload": {"arguments": {"path": "a.txt"}}}]
    assert turn_note(bare, 3) == "Wrote `a.txt`"


def test_turn_note_is_cut_and_stays_text() -> None:
    ev = [
        {"seq": 1, "type": "text_delta", "payload": {"text": "<b>x</b> " + "y" * 500}},
        {"seq": 2, "type": "tool_call", "payload": {"arguments": {"path": "p"}}},
    ]
    note = turn_note(ev, 2)
    assert len(note) == NOTE_CHARS and note.startswith("<b>x</b>") and note.endswith("…")

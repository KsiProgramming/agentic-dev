import { describe, expect, it } from "vitest";

import {
  hunkLines,
  hunkWhy,
  MAX_TOUCHING,
  parseWhy,
  refLabel,
  type FileWhy,
  type WhyRef,
} from "./why";

const call = (seq: number, extra: Partial<WhyRef> = {}): WhyRef => ({
  kind: "call",
  runId: null,
  step: "writer",
  seq,
  callId: `c${seq}`,
  note: `note ${seq}`,
  pass: null,
  ...extra,
});

const hunk = (ms: number, me: number) => ({
  originalStartLineNumber: ms,
  originalEndLineNumber: me,
  modifiedStartLineNumber: ms,
  modifiedEndLineNumber: me,
});

describe("hunkWhy", () => {
  it("gives a hunk its last writer and the earlier ones, newest first", () => {
    const why: FileWhy = {
      ranges: [{ start: 2, end: 4, last: call(9), touched: [call(7), call(3)], touchedMore: 0 }],
      removed: [],
    };
    const [h] = hunkWhy([hunk(2, 4)], why);
    expect(h?.last.seq).toBe(9);
    expect(h?.touching.map((r) => r.seq)).toEqual([7, 3]);
  });

  it("joins a hunk spanning two refs", () => {
    const why: FileWhy = {
      ranges: [
        { start: 2, end: 3, last: call(5), touched: [], touchedMore: 0 },
        { start: 4, end: 6, last: call(12), touched: [call(5)], touchedMore: 0 },
        { start: 20, end: 21, last: call(30), touched: [], touchedMore: 0 },
      ],
      removed: [],
    };
    const [h] = hunkWhy([hunk(2, 6)], why);
    expect(h?.last.seq).toBe(12);
    expect(h?.touching.map((r) => r.seq)).toEqual([5]);
  });

  it("takes a deletion-only hunk's writer from the removal under its line", () => {
    const why: FileWhy = {
      ranges: [{ start: 5, end: 5, last: call(99), touched: [], touchedMore: 0 }],
      removed: [{ afterLine: 3, last: call(4), touched: [] }],
    };
    const [h] = hunkWhy(
      [{ ...hunk(3, 0), originalStartLineNumber: 4, originalEndLineNumber: 4 }],
      why,
    );
    expect(h?.last.seq).toBe(4);
    expect(hunkLines(h!)).toBe("After line 3 (removed)");
  });

  it("ranks another run's call before this run's, and an approver's edit after the calls", () => {
    const carried = call(100, { runId: "11112222-3333" });
    const edit: WhyRef = { ...call(0), kind: "gate_edit", seq: null, step: "g", pass: 1 };
    const why: FileWhy = {
      ranges: [{ start: 1, end: 1, last: call(2), touched: [carried, edit], touchedMore: 0 }],
      removed: [],
    };
    const [h] = hunkWhy([hunk(1, 1)], why);
    expect(h?.last.kind).toBe("gate_edit");
    expect(h?.touching.map((r) => r.seq)).toEqual([2, 100]);
  });

  it("caps the touching refs and counts the rest", () => {
    const many = Array.from({ length: MAX_TOUCHING + 3 }, (_, i) => call(i + 1));
    const why: FileWhy = {
      ranges: [{ start: 1, end: 1, last: call(500), touched: many, touchedMore: 0 }],
      removed: [],
    };
    const [h] = hunkWhy([hunk(1, 1)], why);
    expect(h?.touching).toHaveLength(MAX_TOUCHING);
    expect(h?.more).toBe(3);
  });

  it("leaves out a hunk nothing explains", () => {
    expect(hunkWhy([hunk(10, 12)], { ranges: [], removed: [] })).toEqual([]);
  });
});

describe("parseWhy", () => {
  it("reads the API's shape, and is null without one", () => {
    expect(parseWhy(undefined)).toBeNull();
    expect(parseWhy(null)).toBeNull();
    const why = parseWhy({
      ranges: [
        {
          start: 1,
          end: 2,
          touched_more: 4,
          last: { kind: "gate_edit", step: "g", pass: 2 },
          touched: [{ kind: "call", step: "w", seq: 3, call_id: "c", note: "n", run_id: null }],
        },
        { start: "x" },
      ],
      removed: [{ after_line: 0, last: { kind: "merge" } }],
    });
    expect(why?.ranges).toHaveLength(1);
    expect(why?.ranges[0]?.last.pass).toBe(2);
    expect(why?.ranges[0]?.touched[0]?.note).toBe("n");
    expect(why?.ranges[0]?.touchedMore).toBe(4);
    expect(why?.removed[0]?.last.kind).toBe("merge");
  });
});

describe("refLabel", () => {
  it("names each kind", () => {
    expect(refLabel(call(1))).toBe("writer");
    expect(refLabel(call(1, { runId: "abcdef0123456789" }), "other")).toBe(
      "Written in run abcdef01",
    );
    expect(refLabel(call(1, { runId: "abcdef0123456789" }), "abcdef0123456789")).toBe("writer");
    expect(refLabel({ ...call(1), kind: "gate_edit" })).toBe("Edited at the gate");
    expect(refLabel({ ...call(1), kind: "merge" })).toBe("From the integration merge");
    expect(refLabel({ ...call(1), kind: "unrecorded" })).toBe("No recorded write");
  });
});

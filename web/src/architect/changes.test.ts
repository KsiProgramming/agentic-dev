import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import type { GraphOp } from "@/workflows/ops";

import {
  alsoAdds,
  applySelection,
  decisionOf,
  groupChanges,
  opsOf,
  refusalText,
  withDependencies,
  withoutDependents,
} from "./changes";

interface Fixture {
  message: string;
  base: { root: { steps: { id: string }[] } };
  ops: GraphOp[];
}

/** The fake Architect's chat proposal (`schemas/fixtures/architect/chat-proposal.json`, kept equal
 * to what the worker makes by a worker test). */
const fixture = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../../schemas/fixtures/architect/chat-proposal.json"),
    "utf8",
  ),
) as Fixture;

const agent = (id: string, extra: Record<string, unknown> = {}) => ({
  type: "agent" as const,
  id,
  role: "R",
  instructions: "Do it.",
  ...extra,
});

describe("groupChanges", () => {
  it("groups the fake stack's proposal into three changes", () => {
    const changes = groupChanges(fixture.ops, fixture.base);

    expect(changes.map((c) => [c.id, c.kind, c.opIndexes, c.dependsOn])).toEqual([
      ["add:reviewer", "add", [0], []],
      ["change:plan", "change", [1], []],
      ["add:report", "add", [2], ["add:reviewer"]],
    ]);
    expect(changes[0].rationale).toMatch(/pull request/);
    expect(changes[1].rationale).toBeNull();
  });

  it("turns each kind of op into its change", () => {
    const ops: GraphOp[] = [
      { op: "addNode", node: agent("a", { rationale: "Why a." }), at: { after: "plan" } },
      { op: "setParam", node_id: "plan", path: "instructions", value: "New" },
      { op: "setParam", node_id: "plan", path: "role", value: "Other" },
      { op: "setParam", node_id: null, path: "name", value: "Renamed" },
      { op: "removeNode", node_id: "ship" },
      { op: "connect", from: "plan", to: "ship" },
      { op: "disconnect", from: "plan", to: "old" },
      { op: "wrap", node_ids: ["plan"], with: { type: "loop", id: "again", rationale: "Retry." } },
    ];

    const changes = groupChanges(ops);

    expect(changes.map((c) => c.id)).toEqual([
      "add:a",
      "change:plan",
      "change:document",
      "remove:ship",
      "move:ship",
      "move:old",
      "wrap:again",
    ]);
    expect(changes[1].opIndexes).toEqual([1, 2]); // two setParams on one existing node
    expect(changes.find((c) => c.id === "wrap:again")?.rationale).toBe("Retry.");
  });

  it("puts a setParam on an added node, or inside it, into its add", () => {
    const container = {
      type: "sequence" as const,
      id: "inner",
      steps: [agent("deep")],
    };
    const ops: GraphOp[] = [
      { op: "addNode", node: container },
      { op: "setParam", node_id: "deep", path: "instructions", value: "Deeper" },
      { op: "connect", from: "plan", to: "inner" },
      { op: "setParam", node_id: "inner", path: "rationale", value: "Because." },
    ];

    const changes = groupChanges(ops);

    expect(changes).toHaveLength(1);
    expect(changes[0]).toMatchObject({ id: "add:inner", opIndexes: [0, 1, 2, 3] });
    expect(changes[0].rationale).toBe("Because.");
  });

  it("makes a change depend on the change that adds a node it names", () => {
    const ops: GraphOp[] = [
      { op: "addNode", node: agent("one"), at: { after: "plan" } },
      { op: "addNode", node: agent("two"), at: { after: "one" } },
      { op: "connect", from: "two", to: "ship" },
      { op: "removeNode", node_id: "one" },
    ];

    const changes = groupChanges(ops);

    expect(Object.fromEntries(changes.map((c) => [c.id, c.dependsOn]))).toEqual({
      "add:one": [],
      "add:two": ["add:one"],
      "move:ship": ["add:two"],
      "remove:one": ["add:one"],
    });
  });
});

describe("ticking", () => {
  const changes = groupChanges(fixture.ops, fixture.base);

  it("ticking a change ticks what it needs", () => {
    expect([...withDependencies(new Set(["add:report"]), changes)].sort()).toEqual(
      ["add:reviewer", "add:report"].sort(),
    );
    expect([...withDependencies(new Set(["change:plan"]), changes)]).toEqual(["change:plan"]);
    expect(alsoAdds(changes[2], changes).map((c) => c.id)).toEqual(["add:reviewer"]);
    expect(alsoAdds(changes[0], changes)).toEqual([]);
  });

  it("unticking a change unticks what needs it, however far", () => {
    const all = new Set(changes.map((c) => c.id));

    expect([...withoutDependents(all, changes, "add:reviewer")]).toEqual(["change:plan"]);
    expect(withoutDependents(all, changes, "add:report").size).toBe(2);
  });
});

describe("applying a selection", () => {
  const changes = groupChanges(fixture.ops, fixture.base);

  it("keeps the proposal's order whatever the order of the ticks", () => {
    const chosen = new Set(["add:report", "add:reviewer"]);

    expect(opsOf(chosen, changes, fixture.ops)).toEqual([fixture.ops[0], fixture.ops[2]]);
  });

  it("applies a whole selection and a dependency-closed subset", () => {
    const all = applySelection(fixture.base, fixture.ops);
    const some = applySelection(
      fixture.base,
      opsOf(new Set(["add:reviewer", "change:plan"]), changes, fixture.ops),
    );

    expect(all.ok && all.spec.root.steps.map((s) => s.id)).toEqual([
      "plan",
      "reviewer",
      "report",
      "ship",
    ]);
    expect(some.ok && some.spec.root.steps.map((s) => s.id)).toEqual(["plan", "reviewer", "ship"]);
  });

  it("returns the reason for a subset that does not apply", () => {
    const orphan = applySelection(fixture.base, [fixture.ops[2]]); // `report` after a missing node

    expect(orphan.ok).toBe(false);
    if (!orphan.ok) expect(refusalText(orphan.error)).toMatch(/reviewer.*\(operation 1\)/);
  });

  it("does not change the spec it was given", () => {
    const copy = structuredClone(fixture.base);

    applySelection(fixture.base, fixture.ops);

    expect(fixture.base).toEqual(copy);
  });
});

describe("decisionOf", () => {
  const changes = groupChanges(fixture.ops, fixture.base);

  it("says accepted, partial or rejected with every change marked", () => {
    expect(decisionOf(new Set(changes.map((c) => c.id)), changes).outcome).toBe("accepted");
    expect(decisionOf(new Set(), changes).outcome).toBe("rejected");
    const partial = decisionOf(new Set(["add:reviewer"]), changes);
    expect(partial.outcome).toBe("partial");
    expect(partial.changes).toEqual([
      { id: "add:reviewer", accepted: true },
      { id: "change:plan", accepted: false },
      { id: "add:report", accepted: false },
    ]);
  });
});

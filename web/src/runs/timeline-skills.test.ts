import { describe, expect, it } from "vitest";

import { runEvent } from "./testing";
import { buildTimeline, type Step, type ToolTurn } from "./timeline";
import type { RunEvent } from "./types";

type Ev = [type: string, payload?: RunEvent["payload"], node?: string];

function timeline(events: Ev[]) {
  return buildTimeline(
    events.map(([type, payload, node], i) => ({
      ...runEvent(i + 1, type, payload),
      node_id: node ?? "w",
    })),
  );
}

const started = (version = 2): Ev => ["node_started", { skills: [{ id: "brief", version }] }];
const call = (id: string, name: string, args: Record<string, unknown>): Ev => [
  "tool_call",
  { call_id: id, name, arguments: args },
];
const result = (id: string, error = false): Ev => [
  "tool_result",
  { call_id: id, output: "ok", is_error: error },
];
const load = (more: Record<string, unknown> = {}): Ev => [
  "skill_loaded",
  { skill: "brief", version: 2, path: "SKILL.md", tool: "skills.load", cut: false, ...more },
];
const readLoad = (path = "references/t.md", more: Record<string, unknown> = {}) =>
  load({ tool: "skills.read_file", path, ...more });
const loadCall = (id: string) => call(id, "skills.load", { name: "brief" });

const calls = (step: Step) => step.turns.filter((t): t is ToolTurn => t.kind === "tool");

describe("skills in the timeline (15.6)", () => {
  it("keeps the step's pins", () => {
    expect(timeline([started(3)]).steps[0]!.skills).toEqual([{ id: "brief", version: 3 }]);
  });

  it.each([
    ["before its call, as on Copilot", [load(), loadCall("c1"), result("c1")]],
    ["after its call, as on Claude", [loadCall("c1"), load(), result("c1")]],
  ])("joins a load that comes %s", (_, events) => {
    const step = timeline([started(), ...events]).steps[0]!;
    expect(calls(step)[0]!.skill).toEqual({ version: 2, cut: false, loaded: true });
    expect(step.skillLoads).toEqual([]);
  });

  it("ignores a call_id that names an earlier identical call", () => {
    const step = timeline([
      started(),
      loadCall("c1"),
      load({ call_id: "c1" }),
      result("c1"),
      load({ call_id: "c1", cut: true }),
      loadCall("c2"),
      result("c2"),
    ]).steps[0]!;
    expect(calls(step).map((t) => t.skill?.cut)).toEqual([false, true]);
  });

  it("joins by path, never by order, and uses each load once", () => {
    const step = timeline([
      started(),
      readLoad("references/b.md", { cut: true }),
      readLoad("references/a.md"),
      call("c1", "skills.read_file", { name: "brief", path: "references/a.md" }),
      call("c2", "skills.read_file", { name: "brief", path: "./references//./b.md" }),
      call("c3", "skills.read_file", { name: "brief", path: "references/a.md" }),
    ]).steps[0]!;
    expect(calls(step).map((t) => [t.skill?.loaded, t.skill?.cut])).toEqual([
      [true, false],
      [true, true],
      [false, false],
    ]);
    expect(step.skillLoads).toEqual([]);
  });

  it("keeps a load with no call on the step", () => {
    const step = timeline([started(), readLoad()]).steps[0]!;
    expect(step.skillLoads).toMatchObject([{ skill: "brief", path: "references/t.md" }]);
  });

  it("gives no load to a call the tool refused", () => {
    const step = timeline([
      started(),
      call("c1", "skills.read_file", { name: "brief", path: "references/t.md" }),
      result("c1", true),
      readLoad(),
    ]).steps[0]!;
    expect(calls(step)[0]!.skill?.loaded).toBe(false);
    expect(step.skillLoads).toHaveLength(1);
  });

  it("finds a map item's call, though the event has no item", () => {
    const item = (index: number, ev: Ev): Ev => [ev[0], { ...ev[1], item: index }, ev[2]];
    const built = timeline([
      ["node_started", { items: 2 }, "m"],
      ["map_item_started", { index: 0, item: "api" }, "m"],
      ["map_item_started", { index: 1, item: "web" }, "m"],
      item(0, started()),
      item(1, started()),
      item(1, loadCall("c2")),
      load(),
      item(0, loadCall("c1")),
      load(),
    ]);
    const [first, second] = built.steps[0]!.items!.map((entry) => entry.steps[0]!);
    expect(calls(second!)[0]!.skill?.loaded).toBe(true);
    expect(calls(first!)[0]!.skill?.loaded).toBe(true);
    expect(first!.skillLoads).toEqual([]);
    expect(second!.skillLoads).toEqual([]);
    expect(built.steps).toHaveLength(1);
  });

  it("makes no step of its own for a load", () => {
    expect(timeline([load()]).steps).toEqual([]);
  });
});

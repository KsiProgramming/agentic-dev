import { describe, expect, test } from "vitest";

import type { WorkflowSpec } from "@/runs/graph/spec-graph";

import { withPins } from "./custom-pins";

const spec = (steps: unknown[], pins?: unknown[]) =>
  ({
    spec_version: "0",
    id: "wf",
    name: "wf",
    root: { type: "sequence", id: "root", steps },
    ...(pins ? { custom_tools: pins } : {}),
  }) as unknown as WorkflowSpec;

const agent = (tools: string[]) => ({
  type: "agent",
  id: "a",
  role: "A",
  instructions: "x",
  tools,
});
const published = new Map([["owner", 2]]);

describe("withPins", () => {
  test("a grant adds the pin in the same edit", () => {
    const edit = withPins(
      spec([agent([])]),
      {
        label: "g",
        ops: [{ op: "setParam", node_id: "a", path: "tools", value: ["custom.owner"] }],
      },
      published,
    );
    expect(edit.ops).toHaveLength(2);
    expect(edit.ops[1]).toEqual({
      op: "setParam",
      path: "custom_tools",
      value: [{ id: "owner", version: 2 }],
    });
  });

  test("removing the node that held the last use drops the pin", () => {
    const edit = withPins(
      spec([agent(["custom.owner"])], [{ id: "owner", version: 2 }]),
      { label: "r", ops: [{ op: "removeNode", node_id: "a" }] },
      published,
    );
    expect(edit.ops.at(-1)).toEqual({ op: "setParam", path: "custom_tools", value: null });
  });

  test("a pin nothing named before is left alone, and an edit that cannot apply is unchanged", () => {
    const keep = {
      label: "n",
      ops: [{ op: "setParam", node_id: "a", path: "role", value: "B" }],
    } as const;
    expect(
      withPins(
        spec([agent([])], [{ id: "owner", version: 2 }]),
        { ...keep, ops: [...keep.ops] },
        published,
      ).ops,
    ).toHaveLength(1);
    const broken = { label: "b", ops: [{ op: "removeNode", node_id: "missing" }] } as const;
    expect(
      withPins(spec([agent([])]), { ...broken, ops: [...broken.ops] }, published).ops,
    ).toHaveLength(1);
  });

  test("a tool that is not published yet is not pinned", () => {
    const edit = withPins(
      spec([agent([])]),
      {
        label: "g",
        ops: [{ op: "setParam", node_id: "a", path: "tools", value: ["custom.draft"] }],
      },
      published,
    );
    expect(edit.ops).toHaveLength(1);
  });
});

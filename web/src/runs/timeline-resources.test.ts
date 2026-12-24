import { describe, expect, it } from "vitest";

import { describeTool } from "./console/tool-describe";
import { runEvent } from "./testing";
import { buildTimeline, type ToolTurn } from "./timeline";
import type { RunEvent } from "./types";

type Ev = [type: string, payload?: RunEvent["payload"]];

function step(events: Ev[]) {
  return buildTimeline(
    events.map(([type, payload], i) => ({ ...runEvent(i + 1, type, payload), node_id: "w" })),
  ).steps[0]!;
}

const started: Ev = [
  "node_started",
  {
    resources: [{ connection: "docs", uri_template: "docs://{name}" }],
    prompt: { id: "review", version: 2 },
  },
];
const call = (id: string, uri: string): Ev => [
  "tool_call",
  { call_id: id, name: "resources.read", arguments: { connection: "docs", uri } },
];
const read = (uri: string, more: Record<string, unknown> = {}): Ev => [
  "resource_read",
  { connection: "docs", uri, code: "ok", bytes: 3, ms: 1, cut: false, ...more },
];
const calls = (events: Ev[]) => step(events).turns.filter((t): t is ToolTurn => t.kind === "tool");

describe("MCP resources in the timeline (15.9)", () => {
  it("keeps the step's grants and team prompt", () => {
    const got = step([started]);
    expect(got.resources).toEqual([{ connection: "docs", target: "docs://{name}" }]);
    expect(got.prompt).toEqual({ id: "review", version: 2 });
  });

  it.each([
    ["before its call, as on Copilot", [read("docs://a"), call("c1", "docs://a")]],
    ["after its call, as on Claude", [call("c1", "docs://a"), read("docs://a")]],
  ])("joins a read that comes %s", (_, events) => {
    const got = step([started, ...events]);
    expect(calls([started, ...events])[0]!.resource).toEqual({ code: "ok", cut: false });
    expect(got.resourceReads).toEqual([]);
  });

  it("joins by connection and URI, never by order, and shows a lone read", () => {
    const events: Ev[] = [
      started,
      call("c1", "docs://a"),
      call("c2", "docs://b"),
      read("docs://b", { code: "resource_not_granted" }),
      read("docs://a", { cut: true }),
      read("docs://c"),
    ];
    expect(calls(events).map((t) => t.resource)).toEqual([
      { code: "ok", cut: true },
      { code: "resource_not_granted", cut: false },
    ]);
    expect(step(events).resourceReads.map((r) => r.uri)).toEqual(["docs://c"]);
  });

  it("says from where, when cut and why not", () => {
    const args = { connection: "docs", uri: "docs://a" };
    expect(
      describeTool("resources.read", args, undefined, { code: "ok", cut: true }),
    ).toMatchObject({ target: "docs://a", suffix: "from docs (cut)" });
    expect(
      describeTool("resources.read", args, undefined, { code: "mcp_error", cut: false }).suffix,
    ).toBe("from docs · the server refused");
  });
});

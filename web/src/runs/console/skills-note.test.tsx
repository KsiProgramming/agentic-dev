import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { runEvent } from "../testing";
import { buildTimeline } from "../timeline";
import type { RunEvent } from "../types";
import { TurnsRail } from "./step-view";
import { summarizeTools } from "./tool-describe";

type Ev = [string, RunEvent["payload"]?];

function agentStep(events: Ev[]) {
  return buildTimeline(
    events.map(([type, payload], i) => ({ ...runEvent(i + 1, type, payload), node_id: "w" })),
  ).steps[0]!;
}

const pins: Ev = [
  "node_started",
  {
    skills: [
      { id: "brief", version: 2 },
      { id: "other", version: 1 },
    ],
  },
];
const loadEvent: Ev = [
  "skill_loaded",
  { skill: "brief", version: 2, path: "SKILL.md", tool: "skills.load", cut: false },
];
const call = (id: string, name: string, args: Record<string, unknown>): Ev => [
  "tool_call",
  { call_id: id, name, arguments: args },
];
const result = (id: string): Ev => ["tool_result", { call_id: id, output: "ok", is_error: false }];

describe("Activity: skills", () => {
  it("names the pinned skills and says one was not loaded only once the step ended", () => {
    const events: Ev[] = [pins, loadEvent, call("c1", "skills.load", { name: "brief" })];
    const { unmount } = render(<TurnsRail step={agentStep([...events, result("c1")])} />);
    expect(screen.getByTestId("skills-note").textContent).toBe("Skillsbriefv2otherv1");
    unmount();

    render(<TurnsRail step={agentStep([...events, result("c1"), ["node_completed"]])} />);
    expect(screen.getByTestId("skills-note").textContent).toBe("Skillsbriefv2otherv1not loaded");
  });

  it("shows a load no call shows as its own line", () => {
    render(<TurnsRail step={agentStep([pins, loadEvent])} />);
    expect(screen.getByTestId("skill-load").textContent).toBe("Loaded the skillbriefv2");
  });

  it("summarises loads and file reads apart", () => {
    const step = agentStep([
      pins,
      call("c1", "skills.load", { name: "brief" }),
      call("c2", "skills.read_file", { name: "brief", path: "a.md" }),
      call("c3", "skills.read_file", { name: "brief", path: "b.md" }),
    ]);
    const tools = step.turns.filter((t) => t.kind === "tool");
    expect(summarizeTools(tools)).toBe("Loaded 1 skill, read 2 skill files");
  });
});

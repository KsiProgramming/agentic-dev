import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { DraftNodes, addedIds, draftNodes } from "./draft-nodes";

const SPEC = {
  root: {
    type: "sequence",
    id: "main",
    steps: [
      { type: "agent", id: "plan", role: "P", instructions: "Plan." },
      {
        type: "sequence",
        id: "group",
        rationale: "Keeps the pair together.",
        steps: [
          { type: "agent", id: "write", rationale: "Writes the docs." },
          { type: "agent", id: "check", rationale: "Checks them." },
        ],
      },
      {
        type: "router",
        id: "pick",
        rationale: "Chooses a path.",
        routes: [{ id: "bug", then: { type: "agent", id: "fix", rationale: "Fixes it." } }],
      },
    ],
  },
};
const OPS = [
  {
    op: "addNode",
    node: {
      type: "sequence",
      id: "group",
      steps: [
        { type: "agent", id: "write" },
        { type: "agent", id: "check" },
      ],
    },
    at: { after: "plan" },
  },
  { op: "wrap", node_ids: ["x"], with: { type: "sequence", id: "wrapped" }, sequence_id: "body" },
];

test("the nodes come in reading order with their depth, kind and reason", () => {
  const nodes = draftNodes({ spec: SPEC, ops: OPS });

  expect(nodes.map((n) => [n.id, n.kind, n.depth])).toEqual([
    ["main", "sequence", 0],
    ["plan", "agent", 1],
    ["group", "sequence", 1],
    ["write", "agent", 2],
    ["check", "agent", 2],
    ["pick", "router", 1],
    ["fix", "agent", 2],
  ]);
  expect(nodes.find((n) => n.id === "write")?.rationale).toBe("Writes the docs.");
  expect(nodes.find((n) => n.id === "plan")?.rationale).toBeNull();
});

test("the nodes an addNode or a wrap made are marked added", () => {
  expect([...addedIds(OPS)].sort()).toEqual(["body", "check", "group", "wrapped", "write"]);
  const nodes = draftNodes({ spec: SPEC, ops: OPS });
  expect(nodes.filter((n) => n.added).map((n) => n.id)).toEqual(["group", "write", "check"]);
});

test("there are no nodes while there is no spec", () => {
  expect(draftNodes({ spec: null, ops: [] })).toEqual([]);
  const { container } = render(<DraftNodes draft={{ spec: null, ops: [] }} />);
  expect(container.firstChild).toBeNull();
});

test("a reason is shown as text, never as markup", () => {
  const html = '<img src=x onerror="alert(1)"> **bold** <b>x</b>';
  const spec = {
    root: { type: "sequence", id: "main", steps: [{ type: "agent", id: "a", rationale: html }] },
  };
  const { container } = render(<DraftNodes draft={{ spec, ops: [] }} />);

  const item = within(screen.getAllByTestId("draft-node")[1]!);
  expect(item.getByText(html)).toBeDefined();
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("b")).toBeNull();
  expect(container.querySelector("strong")).toBeNull();
});

test("a nested node is indented under its container", () => {
  render(<DraftNodes draft={{ spec: SPEC, ops: OPS }} />);

  const items = screen.getAllByTestId("draft-node");
  expect(items[0]!.getAttribute("style")).toContain("padding-left: 0rem");
  expect(items[3]!.getAttribute("style")).toContain("padding-left: 2.5rem");
});

// 9.11: the sections a node's reason cites, shown as text before it.
const OUTLINE = [
  { id: "§1", level: 1, title: "Export", start_line: 1, end_line: 9 },
  { id: "§1.1", level: 2, title: "Acceptance criteria", start_line: 3, end_line: 6 },
];
const FILED_SPEC = {
  root: {
    type: "sequence",
    id: "main",
    steps: [
      { type: "agent", id: "write", rationale: "§1.1, §9: Writes what the criteria ask for." },
      { type: "agent", id: "plain", rationale: "No citation here." },
    ],
  },
};

test("a node shows the titles of the sections it cites, an unknown id as it is, before its reason", () => {
  render(<DraftNodes draft={{ spec: FILED_SPEC, ops: [] }} outline={OUTLINE} />);

  const write = screen.getAllByTestId("draft-node").find((n) => within(n).queryByText("write"))!;
  const sections = within(write).getByTestId("draft-node-sections");
  expect(sections.textContent).toBe("§1.1 Acceptance criteria§9");
  const reason = within(write).getByText("Writes what the criteria ask for.");
  // The sections come first, and the reason no longer repeats them.
  expect(sections.compareDocumentPosition(reason) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const plain = screen.getAllByTestId("draft-node").find((n) => within(n).queryByText("plain"))!;
  expect(within(plain).queryByTestId("draft-node-sections")).toBeNull();
  expect(within(plain).getByText("No citation here.")).toBeDefined();
});

test("a draft with no goal file shows the reason as it is, even when it starts with a §", () => {
  render(<DraftNodes draft={{ spec: FILED_SPEC, ops: [] }} />);

  expect(screen.queryByTestId("draft-node-sections")).toBeNull();
  expect(screen.getByText("§1.1, §9: Writes what the criteria ask for.")).toBeDefined();
});

test("a citation is text: markup in a section title is not rendered", () => {
  const hostile = [{ ...OUTLINE[1], title: "<img src=x onerror=alert(1)>" }];
  const { container } = render(
    <DraftNodes draft={{ spec: FILED_SPEC, ops: [] }} outline={hostile} />,
  );

  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText(/<img src=x onerror=alert\(1\)>/)).toBeDefined();
});

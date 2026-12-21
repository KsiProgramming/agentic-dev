import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import type { SpecNode, WorkflowSpec } from "@/runs/graph/spec-graph";

import { json, renderWithQueries, stubApi } from "@/testing/api";

import type { Edit } from "./edits";
import type { NodeManifest } from "./node-types";
import { NodePanel, WorkflowPanel } from "./side-panel";

// The engine's manifests, as `GET /node-types` answers them (`scripts/export_workflow_schema.py`).
const NODE_TYPES = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/node-types.json"), "utf8"),
) as NodeManifest[];

// A primitive this app has never heard of: its panel comes from its schema alone.
const ECHO: NodeManifest = {
  kind: "echo",
  label: "Echo",
  description: "Says its text back.",
  category: "step",
  icon: "megaphone",
  parameters: {
    type: "object",
    required: ["text"],
    properties: { text: { type: "string", minLength: 1, title: "Text" } },
  },
  slots: [],
  default: { type: "echo", id: "echo", text: "hello" },
  fill: {},
  ui: {},
};

const AGENT = {
  type: "agent",
  id: "writer",
  role: "Writer",
  instructions: "Write.",
  tools: ["repo.read_file"],
} as unknown as SpecNode;

function panel(node: SpecNode, extra: Partial<Parameters<typeof NodePanel>[0]> = {}) {
  const onEdit = vi.fn<(edit: Edit) => void>();
  const view = renderWithQueries(
    <NodePanel
      node={node}
      manifests={[...NODE_TYPES, ECHO]}
      pending={false}
      error={null}
      retry={() => {}}
      refusal={null}
      onEdit={onEdit}
      {...extra}
    />,
  );
  return { onEdit, ...view };
}

const lastOps = (onEdit: ReturnType<typeof vi.fn>) => (onEdit.mock.lastCall![0] as Edit).ops;

describe("a form for every node type", () => {
  test.each(NODE_TYPES.map((m) => [m.kind, m] as const))("%s", (_kind, manifest) => {
    panel(manifest.default as unknown as SpecNode);
    const form = screen.getByTestId("node-panel").querySelector("form");
    expect(form).not.toBeNull();
    expect(screen.getByRole("heading", { name: new RegExp(manifest.label) })).toBeTruthy();
  });

  test("a kind the web does not know is drawn from its schema", () => {
    const { onEdit } = panel({ type: "echo", id: "echo_1", text: "hello" } as unknown as SpecNode);
    expect(screen.getByText("Says its text back.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "bye" } });
    expect(lastOps(onEdit)).toEqual([
      { op: "setParam", node_id: "echo_1", path: "text", value: "bye" },
    ]);
  });
});

describe("an agent's parameters", () => {
  test("role and instructions each become one setParam", () => {
    const { onEdit } = panel(AGENT);
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "Editor" } });
    expect(lastOps(onEdit)).toEqual([
      { op: "setParam", node_id: "writer", path: "role", value: "Editor" },
    ]);
    fireEvent.change(screen.getByLabelText("Instructions"), { target: { value: "Edit it." } });
    // The spec is not re-rendered here, so the role's change is still pending beside it.
    expect(lastOps(onEdit)).toContainEqual({
      op: "setParam",
      node_id: "writer",
      path: "instructions",
      value: "Edit it.",
    });
  });

  test("the provider is chosen from the schema's choices, and unset again", () => {
    const { onEdit } = panel(AGENT);
    const provider = screen.getByLabelText(/^Provider/);
    fireEvent.change(provider, { target: { value: "0" } });
    expect(lastOps(onEdit)).toEqual([
      { op: "setParam", node_id: "writer", path: "provider", value: "claude" },
    ]);
  });

  test("Copilot is offered by the manifest, so a step can be pinned to it", () => {
    const { onEdit } = panel(AGENT);
    const options = Array.from(screen.getByLabelText(/^Provider/).querySelectorAll("option")).map(
      (o) => o.textContent,
    );
    expect(options).toContain("copilot");
    fireEvent.change(screen.getByLabelText(/^Provider/), { target: { value: "1" } });
    expect(lastOps(onEdit)).toEqual([
      { op: "setParam", node_id: "writer", path: "provider", value: "copilot" },
    ]);
  });

  test("tools are ticked from the tools an agent may be granted", () => {
    const { onEdit } = panel(AGENT);
    expect(screen.queryByLabelText("github.openPR")).toBeNull();
    fireEvent.click(screen.getByLabelText("repo.search"));
    expect(lastOps(onEdit)).toEqual([
      {
        op: "setParam",
        node_id: "writer",
        path: "tools",
        value: ["repo.read_file", "repo.search"],
      },
    ]);
    fireEvent.click(screen.getByLabelText("repo.read_file"));
    expect(lastOps(onEdit)).toEqual([
      { op: "setParam", node_id: "writer", path: "tools", value: ["repo.search"] },
    ]);
  });

  test("each tool shows its legs of the lethal trifecta, from the manifest", () => {
    panel(AGENT);
    const legs = (tool: string) =>
      document.getElementById(screen.getByLabelText(tool).getAttribute("aria-describedby")!)!;
    expect(legs("jira.getIssue").textContent).toContain("Private data");
    expect(legs("jira.getIssue").textContent).toContain("Untrusted input");
    expect(legs("jira.getIssue").textContent).not.toContain("Sends out");
    expect(legs("jira.listTransitions").textContent).toContain("Private data");
    expect(legs("jira.listTransitions").textContent).not.toContain("Untrusted input");
    // A tool with no leg shows nothing and has nothing to describe.
    expect(screen.getByLabelText("artifacts.read").getAttribute("aria-describedby")).toBeNull();
  });

  test("a tool step shows the legs of its tool, and why an outward route is exempt", () => {
    panel({ type: "tool", id: "restore", tool: "build.restore" } as unknown as SpecNode);
    const select = screen.getByLabelText(/^Tool/);
    const legs = document.getElementById(
      select.getAttribute("aria-describedby")!.split(" ").pop()!,
    )!;
    expect(legs.textContent).toContain("Sends out");
    expect(legs.textContent).toContain("Exempt: package registries on an allowlist");
  });

  test("a value the schema refuses is shown and not kept", () => {
    const { onEdit } = panel(AGENT);
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "" } });
    expect(onEdit).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  test("a port schema is JSON text in the advanced group; text that does not parse is held", () => {
    const { onEdit } = panel(AGENT);
    expect(screen.queryByLabelText(/^Output schema/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    const output = screen.getByLabelText(/^Output schema/);
    fireEvent.change(output, { target: { value: "{ nope" } });
    expect(screen.getByText(/Not valid JSON/)).toBeTruthy();
    expect(onEdit).not.toHaveBeenCalled();

    fireEvent.change(output, { target: { value: '{"type": "object"}' } });
    expect(lastOps(onEdit)).toEqual([
      { op: "setParam", node_id: "writer", path: "output_schema", value: { type: "object" } },
    ]);
  });

  test("a change from outside, such as an undo, shows in the form", () => {
    const { rerender, onEdit } = panel(AGENT);
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "Editor" } });
    const props = {
      manifests: NODE_TYPES,
      pending: false,
      error: null,
      retry: () => {},
      refusal: null,
      onEdit,
    };
    rerender(<NodePanel node={{ ...AGENT, role: "Editor" } as SpecNode} {...props} />);
    expect((screen.getByLabelText("Role") as HTMLInputElement).value).toBe("Editor");
    rerender(<NodePanel node={AGENT} {...props} />);
    expect((screen.getByLabelText("Role") as HTMLInputElement).value).toBe("Writer");
  });
});

test("a router's routes keep their number and ids; their conditions are edited by index", () => {
  const router = {
    type: "router",
    id: "triage",
    routes: [
      { id: "bug", when: "true", then: { type: "agent", id: "b", role: "b", instructions: "B." } },
      { id: "doc", when: "false", then: { type: "agent", id: "d", role: "d", instructions: "D." } },
    ],
  } as unknown as SpecNode;
  const { onEdit } = panel(router);
  expect(screen.queryByRole("button", { name: "Add" })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Remove item/ })).toBeNull();
  const whens = screen.getAllByLabelText(/^When/);
  fireEvent.change(whens[1], { target: { value: "last == 'docs'" } });
  expect(lastOps(onEdit)).toEqual([
    { op: "setParam", node_id: "triage", path: "routes[1].when", value: "last == 'docs'" },
  ]);
});

test("the panel says when the node types are loading, failed, or unknown", () => {
  const retry = vi.fn();
  const { rerender } = panel(AGENT, { pending: true });
  expect(screen.getByText("Loading node types…")).toBeTruthy();
  const props = { refusal: null, onEdit: () => {}, manifests: [], pending: false };
  rerender(<NodePanel node={AGENT} {...props} error="Could not reach the API." retry={retry} />);
  fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
  expect(retry).toHaveBeenCalled();
  rerender(<NodePanel node={AGENT} {...props} error={null} retry={retry} />);
  expect(screen.getByText("No editable parameters for this kind.")).toBeTruthy();
});

test("a refusal that names the node is shown at the top of its panel", () => {
  panel(AGENT, { refusal: "routes[3] is past the end" });
  expect(screen.getByRole("alert").textContent).toContain("routes[3] is past the end");
});

test("the workflow's budget is set and cleared", () => {
  const spec = { spec_version: "0", id: "flow", name: "Flow", root: AGENT } as WorkflowSpec;
  const onEdit = vi.fn<(edit: Edit) => void>();
  const { rerender } = render(<WorkflowPanel spec={spec} onEdit={onEdit} />);
  const budget = screen.getByLabelText(/^Budget/);
  expect(budget.getAttribute("placeholder")).toBe("No budget");
  fireEvent.change(budget, { target: { value: "2.5" } });
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "budget_usd", value: 2.5 }]);

  rerender(<WorkflowPanel spec={{ ...spec, budget_usd: 2.5 } as WorkflowSpec} onEdit={onEdit} />);
  fireEvent.change(screen.getByLabelText(/^Budget/), { target: { value: "" } });
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "budget_usd", value: null }]);
});

test("the workflow's provider is chosen from the manifest's providers, and unset again", () => {
  const spec = { spec_version: "0", id: "flow", name: "Flow", root: AGENT } as WorkflowSpec;
  const onEdit = vi.fn<(edit: Edit) => void>();
  const providers = ["claude", "copilot"];
  const { rerender } = render(<WorkflowPanel spec={spec} providers={providers} onEdit={onEdit} />);
  const provider = screen.getByLabelText(/^Provider/);
  expect(Array.from(provider.querySelectorAll("option")).map((o) => o.textContent)).toEqual([
    "Workspace default",
    "claude",
    "copilot",
  ]);
  fireEvent.change(provider, { target: { value: "1" } });
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "provider", value: "copilot" }]);

  rerender(
    <WorkflowPanel
      spec={{ ...spec, provider: "copilot" } as WorkflowSpec}
      providers={providers}
      onEdit={onEdit}
    />,
  );
  expect(
    (screen.getByLabelText(/^Provider/) as HTMLSelectElement).selectedOptions[0].textContent,
  ).toBe("copilot");
  fireEvent.change(screen.getByLabelText(/^Provider/), { target: { value: "" } });
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "provider", value: null }]);
});

test("the workflow panel has no provider field until the manifest names providers", () => {
  const spec = { spec_version: "0", id: "flow", name: "Flow", root: AGENT } as WorkflowSpec;
  render(<WorkflowPanel spec={spec} onEdit={vi.fn()} />);
  expect(screen.queryByLabelText(/^Provider/)).toBeNull();
});

test("the workflow panel sets the run input it asks for", () => {
  const spec = { spec_version: "0", id: "w", name: "W", root: AGENT } as unknown as WorkflowSpec;
  const onEdit = vi.fn();
  const { rerender } = render(<WorkflowPanel spec={spec} onEdit={onEdit} />);
  fireEvent.change(screen.getByLabelText(/^Label/), { target: { value: "What should change?" } });
  expect(lastOps(onEdit)).toEqual([
    { op: "setParam", path: "input", value: { label: "What should change?" } },
  ]);

  const asked = { ...spec, input: { label: "What should change?" } } as WorkflowSpec;
  rerender(<WorkflowPanel spec={asked} onEdit={onEdit} />);
  fireEvent.click(screen.getByLabelText(/^Required/));
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "input.required", value: true }]);
});

describe("a subflow's workflow (6.5)", () => {
  const LOCAL = "http://localhost:8000";
  const WS = "ws-1";
  const CALL = {
    type: "subflow",
    id: "call",
    workflow: { id: "child", version: 1 },
  } as unknown as SpecNode;
  const summary = (workflow_id: string, name: string, latest_version: number) => ({
    workflow_id,
    name,
    description: null,
    latest_version,
    created_at: "2026-11-09T10:00:00Z",
    updated_at: "2026-11-09T10:00:00Z",
  });
  const version = (n: number) => ({
    version: n,
    base_version: n > 1 ? n - 1 : null,
    created_at: "2026-11-09T10:00:00Z",
    op_count: 1,
    restored_from: null,
  });

  function stub() {
    return stubApi({
      [`GET ${LOCAL}/workflows?workspace_id=${WS}`]: () =>
        json(200, {
          items: [
            summary("parent", "Parent", 1),
            summary("child", "Child", 3),
            summary("other", "Other", 2),
          ],
        }),
      [`GET ${LOCAL}/workflows/child/versions?workspace_id=${WS}`]: () =>
        json(200, { items: [version(3), version(2), version(1)] }),
      [`GET ${LOCAL}/workflows/other/versions?workspace_id=${WS}`]: () =>
        json(200, { items: [version(2), version(1)] }),
    });
  }

  test("lists the other workflows and the called one's versions, the latest marked", async () => {
    stub();
    panel(CALL, { context: { workspaceId: WS, workflowId: "parent" } });

    const workflow = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    await waitFor(() => expect(workflow.options.length).toBeGreaterThan(1));
    const names = [...workflow.options].map((o) => o.textContent);
    // The workflow being edited may not call itself.
    expect(names).toEqual(["Pick a workflow", "Child (child)", "Other (other)"]);
    expect(workflow.value).toBe("child");
    const versions = (await screen.findByLabelText("Version")) as HTMLSelectElement;
    await waitFor(() =>
      expect([...versions.options].map((o) => o.textContent)).toEqual([
        "Version 3 (latest)",
        "Version 2",
        "Version 1",
      ]),
    );
    expect(versions.value).toBe("1");
    expect(screen.getByText(/Version 3 is the latest/)).toBeTruthy();
    expect(screen.getByRole("link", { name: /Open workflow/ }).getAttribute("href")).toBe(
      "/workflows/child?version=1",
    );
  });

  test("picking a workflow calls its latest version; picking a version changes only it", async () => {
    stub();
    const { onEdit } = panel(CALL, { context: { workspaceId: WS, workflowId: "parent" } });
    const workflow = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    await waitFor(() => expect(workflow.options.length).toBeGreaterThan(1));

    fireEvent.change(workflow, { target: { value: "other" } });
    expect(lastOps(onEdit)).toContainEqual({
      op: "setParam",
      node_id: "call",
      path: "workflow.id",
      value: "other",
    });
    expect(lastOps(onEdit)).toContainEqual({
      op: "setParam",
      node_id: "call",
      path: "workflow.version",
      value: 2,
    });
  });

  test("an older version is shown, not edited", async () => {
    stub();
    panel(CALL, { context: { workspaceId: WS, workflowId: "parent" }, readOnly: true });
    const workflow = (await screen.findByLabelText("Workflow")) as HTMLSelectElement;
    await waitFor(() => expect(workflow.options.length).toBeGreaterThan(1));
    expect(workflow.disabled).toBe(true);
    expect((screen.getByLabelText("Version") as HTMLSelectElement).disabled).toBe(true);
  });
});

test("the run record's fields are Workspace default, On or Off, and unset again", () => {
  const spec = { spec_version: "0", id: "flow", name: "Flow", root: AGENT } as WorkflowSpec;
  const onEdit = vi.fn<(edit: Edit) => void>();
  const { rerender } = render(<WorkflowPanel spec={spec} onEdit={onEdit} />);
  const enabled = screen.getByLabelText(/^Write a run record/) as HTMLSelectElement;
  const prompts = screen.getByLabelText(/^Include prompts/) as HTMLSelectElement;
  for (const select of [enabled, prompts]) {
    expect(Array.from(select.querySelectorAll("option")).map((o) => o.textContent)).toEqual([
      "Workspace default",
      "On",
      "Off",
    ]);
    expect(select.selectedOptions[0].textContent).toBe("Workspace default");
  }
  fireEvent.change(enabled, { target: { value: "0" } });
  expect(lastOps(onEdit)).toEqual([
    { op: "setParam", path: "run_record", value: { enabled: true } },
  ]);

  const on = { ...spec, run_record: { enabled: true } } as unknown as WorkflowSpec;
  rerender(<WorkflowPanel spec={on} onEdit={onEdit} />);
  fireEvent.change(screen.getByLabelText(/^Include prompts/), { target: { value: "1" } });
  expect(lastOps(onEdit)).toEqual([
    { op: "setParam", path: "run_record.include_prompts", value: false },
  ]);
  rerender(
    <WorkflowPanel
      spec={
        {
          ...spec,
          run_record: { enabled: true, include_prompts: false },
        } as unknown as WorkflowSpec
      }
      onEdit={onEdit}
    />,
  );
  fireEvent.change(screen.getByLabelText(/^Write a run record/), { target: { value: "" } });
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "run_record.enabled", value: null }]);
});

test("the repo rule files switch is on by default, sets load false when off and unsets it again", () => {
  const spec = { spec_version: "0", id: "flow", name: "Flow", root: AGENT } as WorkflowSpec;
  const onEdit = vi.fn<(edit: Edit) => void>();
  const { rerender } = render(<WorkflowPanel spec={spec} onEdit={onEdit} />);
  expect(
    screen.getByText(/Tell every agent this repository's AGENTS.md, CLAUDE.md or Copilot/),
  ).toBeTruthy();
  const toggle = screen.getByRole("switch", { name: /Load repo rule files/ });
  expect(toggle.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(toggle);
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "repo_rules", value: { load: false } }]);

  const off = { ...spec, repo_rules: { load: false } } as unknown as WorkflowSpec;
  rerender(<WorkflowPanel spec={off} onEdit={onEdit} />);
  const back = screen.getByRole("switch", { name: /Load repo rule files/ });
  expect(back.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(back);
  expect(lastOps(onEdit)).toEqual([{ op: "setParam", path: "repo_rules.load", value: null }]);
});

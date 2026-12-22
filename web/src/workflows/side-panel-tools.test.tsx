import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import type { SpecNode, WorkflowSpec } from "@/runs/graph/spec-graph";
import { json, renderWithQueries, stubApi } from "@/testing/api";
import { PATH_SCHEMA, toolVersion, WS } from "@/tools/tool-fixtures";

import { applyOps } from "./ops";
import type { Edit } from "./edits";
import type { NodeManifest } from "./node-types";
import { NodePanel } from "./side-panel";

vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

const NODE_TYPES = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/node-types.json"), "utf8"),
) as NodeManifest[];

function summary(id: string, over: Record<string, unknown> = {}) {
  return {
    tool_id: id,
    connection_id: "team-api",
    description: `The ${id} tool.`,
    latest_version: 2,
    published_version: 2,
    writes: false,
    reads_private: true,
    reads_untrusted: false,
    sends_out: false,
    updated_at: "2026-12-21T10:00:00Z",
    ...over,
  };
}

const TOOLS_ROUTE = `GET /tools?workspace_id=${WS}`;
const AGENT = { type: "agent", id: "writer", role: "W", instructions: "Write.", tools: [] };

function spec(node: Record<string, unknown>, pins?: { id: string; version: number }[]) {
  return {
    spec_version: "0",
    id: "wf",
    name: "wf",
    root: { type: "sequence", id: "root", steps: [node] },
    ...(pins ? { custom_tools: pins } : {}),
  } as unknown as WorkflowSpec;
}

function panel(node: Record<string, unknown>, workflow: WorkflowSpec) {
  const onEdit = vi.fn<(edit: Edit) => void>();
  renderWithQueries(
    <NodePanel
      node={node as unknown as SpecNode}
      manifests={NODE_TYPES}
      pending={false}
      error={null}
      retry={() => {}}
      refusal={null}
      context={{ workspaceId: WS, workflowId: "wf" }}
      spec={workflow}
      onEdit={onEdit}
    />,
  );
  return onEdit;
}

describe("the team tools picker", () => {
  test("ticking a tool grants it and pins its published version in one edit", async () => {
    stubApi({
      [TOOLS_ROUTE]: () =>
        json(200, { items: [summary("owner"), summary("draft", { published_version: null })] }),
    });
    const onEdit = panel(AGENT, spec(AGENT));
    fireEvent.click(await screen.findByLabelText("custom.owner"));
    const edit = onEdit.mock.lastCall![0];
    expect(edit.ops).toEqual([
      { op: "setParam", node_id: "writer", path: "tools", value: ["custom.owner"] },
      { op: "setParam", path: "custom_tools", value: [{ id: "owner", version: 2 }] },
    ]);
    // A tool never published is not offered.
    expect(screen.queryByLabelText("custom.draft")).toBeNull();
    expect(screen.getByRole("group", { name: "Team tools" })).toBeTruthy();
  });

  test("unticking the last use removes the pin, and a pin another node still needs stays", async () => {
    stubApi({ [TOOLS_ROUTE]: () => json(200, { items: [summary("owner")] }) });
    const mine = { ...AGENT, tools: ["custom.owner"] };
    const onEdit = panel(mine, spec(mine, [{ id: "owner", version: 2 }]));
    fireEvent.click(await screen.findByLabelText("custom.owner"));
    expect(onEdit.mock.lastCall![0].ops).toEqual([
      { op: "setParam", node_id: "writer", path: "tools", value: [] },
      { op: "setParam", path: "custom_tools", value: null },
    ]);
  });

  test("a pin another node still needs stays when one node lets go", async () => {
    stubApi({ [TOOLS_ROUTE]: () => json(200, { items: [summary("owner")] }) });
    const mine = { ...AGENT, tools: ["custom.owner"] };
    const other = { type: "tool", id: "t", tool: "custom.owner", args: {} };
    const both = {
      ...spec(mine, [{ id: "owner", version: 2 }]),
      root: { type: "sequence", id: "root", steps: [mine, other] },
    } as unknown as WorkflowSpec;
    const onEdit = vi.fn<(edit: Edit) => void>();
    renderWithQueries(
      <NodePanel
        node={mine as unknown as SpecNode}
        manifests={NODE_TYPES}
        pending={false}
        error={null}
        retry={() => {}}
        refusal={null}
        context={{ workspaceId: WS, workflowId: "wf" }}
        spec={both}
        onEdit={onEdit}
      />,
    );
    fireEvent.click(await screen.findByLabelText("custom.owner"));
    expect(
      onEdit.mock.lastCall![0].ops.every(
        (op) => op.op === "setParam" && op.path !== "custom_tools",
      ),
    ).toBe(true);
  });

  test("a tool that writes is listed but disabled for an agent, with the reason", async () => {
    stubApi({
      [TOOLS_ROUTE]: () =>
        json(200, { items: [summary("post_note", { writes: true, sends_out: true })] }),
    });
    panel(AGENT, spec(AGENT));
    const box = await screen.findByLabelText("custom.post_note");
    expect((box as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText(/tool node after a gate/)).toBeTruthy();
  });

  test("a tool node may pick a tool that writes, which pins it", async () => {
    stubApi({
      [TOOLS_ROUTE]: () =>
        json(200, { items: [summary("post_note", { writes: true, sends_out: true })] }),
    });
    const node = { type: "tool", id: "t", tool: "repo.list_files", args: {} };
    const onEdit = panel(node, spec(node));
    await waitFor(() =>
      expect(
        Array.from(screen.getByLabelText(/^Tool/).querySelectorAll("option")).map(
          (o) => o.textContent,
        ),
      ).toContain("custom.post_note"),
    );
    const select = screen.getByLabelText(/^Tool/) as HTMLSelectElement;
    const index = Array.from(select.options).find(
      (o) => o.textContent === "custom.post_note",
    )!.value;
    fireEvent.change(select, { target: { value: index } });
    expect(onEdit.mock.lastCall![0].ops).toEqual([
      { op: "setParam", node_id: "t", path: "tool", value: "custom.post_note" },
      { op: "setParam", node_id: "t", path: "args", value: null },
      { op: "setParam", path: "custom_tools", value: [{ id: "post_note", version: 2 }] },
    ]);
  });

  test("an older pin offers the newer version, and Use v3 moves the pin", async () => {
    stubApi({
      [TOOLS_ROUTE]: () =>
        json(200, { items: [summary("owner", { published_version: 3, latest_version: 3 })] }),
    });
    const mine = { ...AGENT, tools: ["custom.owner"] };
    const workflow = spec(mine, [{ id: "owner", version: 2 }]);
    const onEdit = panel(mine, workflow);
    expect(await screen.findByText(/v2 pinned · v3 available/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use v3" }));
    const edit = onEdit.mock.lastCall![0];
    expect(edit.ops).toEqual([
      { op: "setParam", path: "custom_tools", value: [{ id: "owner", version: 3 }] },
    ]);
    expect(applyOps(workflow, edit.ops).custom_tools).toEqual([{ id: "owner", version: 3 }]);
  });

  test("a tool node's args are drawn from the pinned version's input schema", async () => {
    stubApi({
      [TOOLS_ROUTE]: () => json(200, { items: [summary("owner")] }),
      [`GET /tools/owner?workspace_id=${WS}&version=2`]: () =>
        json(200, toolVersion({ tool_id: "owner", version: 2, input_schema: PATH_SCHEMA })),
    });
    const node = { type: "tool", id: "t", tool: "custom.owner", args: {} };
    const onEdit = panel(node, spec(node, [{ id: "owner", version: 2 }]));
    const field = await screen.findByLabelText(/path/i);
    fireEvent.change(field, { target: { value: "docs" } });
    await waitFor(() =>
      expect(onEdit.mock.lastCall![0].ops).toContainEqual({
        op: "setParam",
        node_id: "t",
        path: "args",
        value: { path: "docs" },
      }),
    );
  });

  test.each([
    ["values of every shape", { path: "docs", depth: 3, filter: { field: "a" }, ids: [1, 2] }],
    ["values the form cannot hold", { path: 5, depth: "three", filter: [], other: true }],
    ["nothing", {}],
  ])("opening a tool node with %s saved makes no edit", async (_, args) => {
    const schema = {
      type: "object",
      properties: {
        path: { type: "string" },
        depth: { type: "integer", default: 1 },
        filter: { type: "object", properties: { field: { type: "string" } } },
        ids: { type: "array", items: { type: "integer" } },
        lang: { type: "string" },
      },
    };
    stubApi({
      [TOOLS_ROUTE]: () => json(200, { items: [summary("owner")] }),
      [`GET /tools/owner?workspace_id=${WS}&version=2`]: () =>
        json(200, toolVersion({ tool_id: "owner", version: 2, input_schema: schema })),
    });
    const node = { type: "tool", id: "t", tool: "custom.owner", args };
    const onEdit = panel(node, spec(node, [{ id: "owner", version: 2 }]));

    const lang = await screen.findByLabelText<HTMLTextAreaElement>("Lang (optional)");
    // A node's arguments are never given the console's English.
    expect(lang.value).toBe("");
    await new Promise((done) => setTimeout(done, 50));
    expect(onEdit).not.toHaveBeenCalled();

    // What was saved is on screen, and editing one field keeps the rest.
    fireEvent.change(lang, { target: { value: "fr" } });
    await waitFor(() => expect(onEdit).toHaveBeenCalled());
    const [op] = onEdit.mock.lastCall![0].ops;
    const sent = op?.op === "setParam" ? (op.value as Record<string, unknown>) : {};
    expect(sent).toMatchObject({ ...args, lang: "fr" });
  });
});

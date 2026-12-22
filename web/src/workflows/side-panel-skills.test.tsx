import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { SpecNode, WorkflowSpec } from "@/runs/graph/spec-graph";
import { summary, version, WS } from "@/skills/fixtures";
import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";

import type { Edit } from "./edits";
import type { NodeManifest } from "./node-types";
import { applyOps } from "./ops";
import { NodePanel } from "./side-panel";

vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

afterEach(() => vi.unstubAllGlobals());

const NODE_TYPES = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/node-types.json"), "utf8"),
) as NodeManifest[];

const Q = `workspace_id=${WS}`;
const LIST = `GET /skills?${Q}`;
const AGENT = { type: "agent", id: "writer", role: "W", instructions: "Write.", tools: [] };

const spec = (node: Record<string, unknown>) =>
  ({
    spec_version: "0",
    id: "wf",
    name: "wf",
    root: { type: "sequence", id: "root", steps: [node] },
  }) as unknown as WorkflowSpec;

const published = (id: string, v: number, tools: string[] = []) =>
  summary({
    skill_id: id,
    name: id,
    latest_version: v,
    published_version: v,
    published: { version: v, description: `${id} at v${v}.`, tools },
  });

function panel(node: Record<string, unknown>, routes: Routes, readOnly = false) {
  stubApi({ [`GET /tools?${Q}`]: () => json(200, { items: [] }), ...routes });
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
      spec={spec(node)}
      readOnly={readOnly}
      onEdit={onEdit}
    />,
  );
  return onEdit;
}

const row = async (name: string) => {
  await screen.findByRole("checkbox", { name });
  return screen.getByRole("list", { name: "Skills" }).querySelector(`[data-skill="${name}"]`)!;
};

describe("the skills picker", () => {
  test("lists published skills; attaching pins the latest published one and grants nothing", async () => {
    const onEdit = panel(AGENT, {
      [LIST]: () =>
        json(200, {
          items: [
            published("module-brief", 2, ["repo.read_file"]),
            summary({ skill_id: "draft-only", published_version: null, published: null }),
          ],
        }),
    });
    const listed = await row("module-brief");
    expect(listed.textContent).toContain("module-brief at v2.");
    expect(listed.textContent).toContain("Needs repo.read_file");
    expect(screen.queryByRole("checkbox", { name: "draft-only" })).toBeNull();

    fireEvent.click(screen.getByRole("checkbox", { name: "module-brief" }));

    const edit = onEdit.mock.lastCall![0];
    expect(edit.ops).toEqual([
      {
        op: "setParam",
        node_id: "writer",
        path: "skills",
        value: [{ id: "module-brief", version: 2 }],
      },
    ]);
  });

  test("a missing tool is named and Grant adds it to tools as one edit of its own", async () => {
    const node = {
      ...AGENT,
      tools: ["repo.search"],
      skills: [{ id: "module-brief", version: 2 }],
    };
    const onEdit = panel(node, {
      [LIST]: () =>
        json(200, { items: [published("module-brief", 2, ["repo.read_file", "repo.search"])] }),
    });
    const attached = await row("module-brief");
    await waitFor(() => expect(attached.textContent).toContain("does not grant repo.read_file"));

    fireEvent.click(within(attached as HTMLElement).getByRole("button", { name: "Grant 1 tool" }));

    const edit = onEdit.mock.lastCall![0];
    expect(edit.key).toBeUndefined();
    expect(edit.ops).toEqual([
      {
        op: "setParam",
        node_id: "writer",
        path: "tools",
        value: ["repo.search", "repo.read_file"],
      },
    ]);
  });

  test("an older pin reads its own tools and Use v2 moves it", async () => {
    const node = { ...AGENT, skills: [{ id: "module-brief", version: 1 }] };
    const onEdit = panel(node, {
      [LIST]: () => json(200, { items: [published("module-brief", 2, ["repo.search"])] }),
      [`GET /skills/module-brief?${Q}&version=1`]: () =>
        json(200, version({ published_at: "2026-12-20T00:00:00Z", tools: ["repo.read_file"] })),
    });
    const attached = await row("module-brief");
    await waitFor(() => expect(attached.textContent).toContain("Needs repo.read_file"));
    expect(attached.textContent).toContain("v1 pinned · v2 available");
    expect(attached.textContent).not.toContain("draft");

    fireEvent.click(within(attached as HTMLElement).getByRole("button", { name: "Use v2" }));

    const edit = onEdit.mock.lastCall![0];
    expect(applyOps(spec(node), edit.ops).root).toMatchObject({
      steps: [{ skills: [{ id: "module-brief", version: 2 }] }],
    });
  });

  test("a draft or unknown pin is shown, says so and can be removed", async () => {
    const node = {
      ...AGENT,
      skills: [
        { id: "module-brief", version: 3 },
        { id: "gone", version: 1 },
      ],
    };
    const onEdit = panel(node, {
      [LIST]: () => json(200, { items: [published("module-brief", 2)] }),
      [`GET /skills/module-brief?${Q}&version=3`]: () => json(200, version({ version: 3 })),
    });
    const draft = await row("module-brief");
    await waitFor(() => expect(draft.textContent).toContain("v3 is a draft"));
    expect(draft.textContent).not.toContain("Use v2");
    const gone = await row("gone");
    await waitFor(() => expect(gone.textContent).toContain("no skill with this id"));

    fireEvent.click(screen.getByRole("checkbox", { name: "gone" }));

    expect(applyOps(spec(node), onEdit.mock.lastCall![0].ops).root).toMatchObject({
      steps: [{ skills: [{ id: "module-brief", version: 3 }] }],
    });
  });

  test("at most 8 are attached", async () => {
    const all = Array.from({ length: 9 }, (_, i) => published(`s${i}`, 1));
    const node = {
      ...AGENT,
      skills: all.slice(0, 8).map((s) => ({ id: s.skill_id, version: 1 })),
    };
    panel(node, { [LIST]: () => json(200, { items: all }) });
    const ninth = await screen.findByRole("checkbox", { name: "s8" });
    expect((ninth as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/at most 8 skills/)).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "s0" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
  });

  test("when the list does not load, attached skills stay listed and removable", async () => {
    const node = { ...AGENT, skills: [{ id: "module-brief", version: 1 }] };
    const onEdit = panel(node, { [LIST]: () => json(500, { detail: "boom" }) });
    await screen.findByRole("button", { name: "Retry" });
    fireEvent.click(screen.getByRole("checkbox", { name: "module-brief" }));
    expect(onEdit.mock.lastCall![0].ops).toEqual([
      { op: "setParam", node_id: "writer", path: "skills", value: [] },
    ]);
  });

  test("an older version of a workflow is read, not edited", async () => {
    const node = { ...AGENT, skills: [{ id: "module-brief", version: 1 }] };
    panel(
      node,
      {
        [LIST]: () => json(200, { items: [published("module-brief", 2, ["repo.search"])] }),
        [`GET /skills/module-brief?${Q}&version=1`]: () =>
          json(200, version({ tools: ["repo.read_file"] })),
      },
      true,
    );
    const attached = await row("module-brief");
    await waitFor(() => expect(attached.textContent).toContain("does not grant"));
    expect(screen.queryByRole("button", { name: /Grant|Use v/ })).toBeNull();
    expect(
      (screen.getByRole("checkbox", { name: "module-brief" }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { SpecNode, WorkflowSpec } from "@/runs/graph/spec-graph";
import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";
import { CONNECTIONS_ROUTE, HTTP_CONNECTION, MCP_CONNECTION, WS } from "@/tools/tool-fixtures";

import { diffSpecs } from "./diff";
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
const AGENT = { type: "agent", id: "writer", role: "W", instructions: "Write.", tools: [] };

const spec = (node: Record<string, unknown>) =>
  ({
    spec_version: "0",
    id: "wf",
    name: "wf",
    root: { type: "sequence", id: "root", steps: [node] },
  }) as unknown as WorkflowSpec;

const nodeOf = (s: WorkflowSpec) => (s.root as unknown as { steps: SpecNode[] }).steps[0];

const version = (v: number, text: string, args: string[]) => ({
  prompt_id: "review-change",
  version: v,
  description: "Reviews.",
  text,
  arguments: args.map((name) => ({ name, required: name === "area", description: null })),
  source: { connection: "team-mcp", prompt: "review", captured_at: "2026-12-20T10:00:00Z" },
  created_at: "2026-12-20T10:00:00Z",
  published: true,
  published_at: "2026-12-20T10:00:00Z",
});

const V1 = version(1, "Review {{area}} in a {{tone}} tone.", ["area", "tone"]);
const V2 = version(2, "Check {{area}}.", ["area"]);

const routes = (versions: unknown[]): Routes => ({
  [`GET /tools?${Q}`]: () => json(200, { items: [] }),
  [`GET /skills?${Q}`]: () => json(200, { items: [] }),
  [`GET /prompts?${Q}`]: () =>
    json(200, {
      items: [
        { id: "review-change", description: "Reviews.", latest_version: 2, published_version: 1 },
        { id: "draft-only", description: "Draft.", latest_version: 1, published_version: null },
      ],
    }),
  [`GET /prompts/review-change/versions?${Q}`]: () => json(200, { items: versions }),
});

/** The panel over a spec that keeps its edits, with an undo that drops the last one, as the
 * builder does (an edit with the same key replaces the one before). */
function panel(node: Record<string, unknown>, extra: Routes) {
  const fetch = stubApi(extra);
  const edits: Edit[] = [];
  const base = spec(node);
  const current = () => edits.reduce((s, e) => applyOps(s, e.ops), base);
  let undo = () => {};
  function Harness() {
    const [, setTick] = useState(0);
    undo = () => {
      edits.pop();
      setTick((t) => t + 1);
    };
    const now = current();
    return (
      <NodePanel
        node={nodeOf(now)}
        manifests={NODE_TYPES}
        pending={false}
        error={null}
        retry={() => {}}
        refusal={null}
        context={{ workspaceId: WS, workflowId: "wf" }}
        spec={now}
        onEdit={(edit) => {
          if (edit.key && edits.at(-1)?.key === edit.key) edits.pop();
          edits.push(edit);
          setTick((t) => t + 1);
        }}
      />
    );
  }
  renderWithQueries(<Harness />);
  return { fetch, edits, node: () => nodeOf(current()) as never, undo: () => undo() };
}

const promptSelect = () => screen.findByRole("combobox", { name: "Prompt" });

describe("instructions from a team prompt", () => {
  test("choosing one is one edit of two ops, and one undo brings the old text back", async () => {
    const view = panel(AGENT, routes([V1]));
    fireEvent.click(screen.getByRole("radio", { name: "Team prompt" }));
    expect(view.edits).toHaveLength(0);
    const select = await promptSelect();
    expect(within(select).queryByRole("option", { name: "draft-only" })).toBeNull();

    fireEvent.change(select, { target: { value: "review-change" } });

    expect(view.edits).toHaveLength(1);
    expect(view.edits[0].ops).toEqual([
      { op: "setParam", node_id: "writer", path: "instructions", value: null },
      {
        op: "setParam",
        node_id: "writer",
        path: "instructions_from",
        value: { prompt: "review-change", version: 1 },
      },
    ]);
    act(() => view.undo());
    expect(view.node()).toEqual(AGENT);
    expect(screen.getByRole("textbox", { name: "Instructions" })).toHaveProperty("value", "Write.");
  });

  test("typing instructions never removes a field the form holds as invalid", () => {
    const view = panel(AGENT, routes([V1]));
    fireEvent.change(screen.getByRole("textbox", { name: /^Role/ }), { target: { value: "" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Instructions" }), {
      target: { value: "Write well." },
    });
    expect(view.node()).toMatchObject({ role: "W", instructions: "Write well." });
  });

  test("arguments are written, previewed in one pass, and going back restores the text", async () => {
    const view = panel(AGENT, routes([V1]));
    fireEvent.click(screen.getByRole("radio", { name: "Team prompt" }));
    fireEvent.change(await promptSelect(), { target: { value: "review-change" } });
    const area = await screen.findByRole("textbox", { name: /^area/ });
    const preview = () => screen.getByRole("region", { name: "Preview" }).textContent;
    expect(preview()).toContain("Review {{area}} in a  tone.");

    fireEvent.change(area, { target: { value: "{{tone}}" } });
    fireEvent.change(screen.getByRole("textbox", { name: /^tone/ }), {
      target: { value: "kind" },
    });

    expect(preview()).toContain("Review {{tone}} in a kind tone.");
    expect(view.node()).toMatchObject({
      instructions_from: { arguments: { area: "{{tone}}", tone: "kind" } },
    });

    fireEvent.click(screen.getByRole("radio", { name: "Written here" }));
    expect(view.node()).toEqual(AGENT);
    expect(view.edits.at(-1)!.ops).toHaveLength(2);
    expect(view.edits.at(-1)!.key).toBeUndefined();
  });

  test("a newer published version is offered, and keeps only the arguments it declares", async () => {
    const node = {
      type: "agent",
      id: "writer",
      role: "W",
      instructions_from: {
        prompt: "review-change",
        version: 1,
        arguments: { area: "docs", tone: "kind" },
      },
    };
    const view = panel(node, routes([V2, V1]));
    expect(await screen.findByText("v1 pinned · v2 available")).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Use v2" }));

    expect(view.node()).toMatchObject({
      instructions_from: { prompt: "review-change", version: 2, arguments: { area: "docs" } },
    });
    expect(screen.queryByRole("textbox", { name: /^tone/ })).toBeNull();
  });

  test("an emptied text is kept out of the spec, and a reviewer is offered neither", () => {
    const view = panel({ ...AGENT, review: {} }, routes([]));
    expect(screen.queryByRole("radio", { name: "Team prompt" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add resource" })).toBeNull();

    fireEvent.change(screen.getByRole("textbox", { name: "Instructions" }), {
      target: { value: "" },
    });

    expect(screen.getByText("Instructions are required.")).toBeDefined();
    expect(view.edits).toHaveLength(0);
  });

  test("a diff names the prompt and version", () => {
    const at = (v: number) =>
      spec({
        type: "agent",
        id: "writer",
        role: "W",
        instructions_from: { prompt: "p", version: v },
      });
    expect(diffSpecs(at(1), at(2)).nodes.get("writer")).toMatchObject({
      changes: [{ path: "instructions_from", before: "p v1", after: "p v2" }],
    });
  });
});

const SESSIONS = "/tool-connections/team-mcp/explorer-sessions";
const at = (method: string, path: string) => `${method} ${SESSIONS}/s1${path}?${Q}`;

const sessionRoutes: Routes = {
  ...routes([]),
  [CONNECTIONS_ROUTE]: () => json(200, { items: [HTTP_CONNECTION, MCP_CONNECTION] }),
  [`POST ${SESSIONS}?${Q}`]: () =>
    json(201, { session_id: "s1", capabilities: { resources: true } }),
  [at("GET", "/resources")]: () =>
    json(200, {
      items: [{ uri: "docs://guide", name: "guide", description: "<b>Server says</b>" }],
    }),
  [at("GET", "/resource-templates")]: () =>
    json(200, { items: [{ uri_template: "notes://{topic}", name: "notes", variables: [] }] }),
  [at("DELETE", "")]: () => new Response(null, { status: 204 }),
};

async function openPicker() {
  fireEvent.click(screen.getByRole("button", { name: "Add resource" }));
  const select = await screen.findByRole("combobox", { name: "Connection" });
  expect(within(select).queryByRole("option", { name: "Team API" })).toBeNull();
  fireEvent.change(select, { target: { value: "team-mcp" } });
}

describe("the resources picker", () => {
  test("grants a listed resource with the author's words only, and closes the session", async () => {
    const view = panel(AGENT, sessionRoutes);
    await openPicker();

    fireEvent.click(await screen.findByRole("button", { name: /docs:\/\/guide/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "What it holds (optional)" }), {
      target: { value: "The guide" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(view.node()).toMatchObject({
      resources: [{ connection: "team-mcp", uri: "docs://guide", description: "The guide" }],
    });
    await waitFor(() => expect(requested(view.fetch)).toContain(at("DELETE", "")));

    fireEvent.click(screen.getByRole("button", { name: "Remove docs://guide" }));
    expect(view.node()).toMatchObject({ resources: [] });
  });

  test("a typed template can be added when the server does not answer", async () => {
    const view = panel(AGENT, {
      ...sessionRoutes,
      [`POST ${SESSIONS}?${Q}`]: () =>
        json(502, { detail: { code: "unreachable", message: "No answer." } }),
    });
    await openPicker();
    expect(await screen.findByText(/You can still type a URI/)).toBeDefined();

    fireEvent.change(screen.getByRole("textbox", { name: "URI or URI template" }), {
      target: { value: "notes://{topic}" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(view.node()).toMatchObject({
      resources: [{ connection: "team-mcp", uri_template: "notes://{topic}" }],
    });
  });

  test("a step takes eight at most", () => {
    const resources = Array.from({ length: 8 }, (_, i) => ({
      connection: "team-mcp",
      uri: `docs://${i}`,
    }));
    panel({ ...AGENT, resources }, routes([]));

    expect(screen.queryByRole("button", { name: "Add resource" })).toBeNull();
    expect(screen.getByText("A step reads at most 8 resources.")).toBeDefined();
  });
});

import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { runEvent } from "../src/runs/testing";

import { startRun, WRITER } from "./runs";
import { createWorkflow, getWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 15.9, its "Done when": a tech lead grants an agent a server's resource and takes a
 * node's instructions from a published copy of a server's prompt, with no JSON typed; a run's
 * Activity names the resource read and the prompt version.
 *
 * Like `explorer.spec.ts` the first two need the team service and a stack that can reach it
 * (`E2E_TEAM_TOOL_URL`, `USER_TOOLS_ALLOWED_NETWORKS`); without the URL they are skipped. They
 * start their own stub two ports above the URL's. */

const TOKEN = "e2e-team-token";
const URL_FOR_API = process.env.E2E_TEAM_TOOL_URL;

const port = () => Number(new URL(URL_FOR_API!).port || "8765") + 2;

let stub: ChildProcess | undefined;

test.beforeAll(async () => {
  if (!URL_FOR_API) return;
  stub = spawn("uv", ["run", "python", "scripts/dev/team_tool_stub.py", "--port", `${port()}`], {
    cwd: path.resolve(__dirname, "../.."),
    env: { ...process.env, TEAM_TOOL_TOKEN: TOKEN },
    stdio: "ignore",
  });
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port()}/received`);
      if (r.status < 500) return;
    } catch {
      /* not up yet */
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error("the team tool stub did not start");
});

test.afterAll(() => {
  if (stub?.pid && process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(stub.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    stub?.kill();
  }
});

async function connect(page: Page, id: string) {
  const url = new URL(URL_FOR_API!);
  url.port = `${port()}`;
  url.pathname = "/mcp";
  const created = await page.request.post(`${apiURL}/tool-connections`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      connection_id: id,
      name: id,
      kind: "mcp",
      base_url: url.toString(),
      auth: "bearer",
      secret: TOKEN,
    },
  });
  expect(created.status(), await created.text()).toBe(201);
}

async function panelOf(page: Page, node: string) {
  await page.getByRole("button", { name: `Edit parameters of ${node}` }).click();
  return page.getByTestId("node-panel").filter({ visible: true });
}

async function save(page: Page, version: number) {
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("builder-status")).toContainText(`Version ${version}`);
}

const writer = { type: "agent", id: "writer", role: "Writer", instructions: "Say hello." };

const workflow = (id: string) => ({
  spec_version: "0",
  id,
  name: "E2E MCP flows",
  root: { type: "sequence", id: "main", steps: [writer] },
});

const stored = async (page: Page, id: string) =>
  (await getWorkflow(page.request, id)).spec.root.steps[0] as unknown as Record<string, unknown>;

test("grant a server's resource from the side panel: no JSON typed", async ({ page, request }) => {
  test.skip(!URL_FOR_API, "set E2E_TEAM_TOOL_URL to run against the team tool stub");
  test.slow();
  const stamp = Date.now();
  const connection = `e2e-res-${stamp}`;
  const id = `e2e-mcp-res-${stamp}`;
  await connect(page, connection);
  await createWorkflow(request, workflow(id));

  await page.goto(`/workflows/${id}`);
  const panel = await panelOf(page, "writer");
  await panel.getByRole("button", { name: "Add resource" }).click();
  await panel.getByLabel("Connection").selectOption(connection);
  const list = panel.getByRole("list", { name: "The server's resources" });
  await list.getByRole("button", { name: /team:\/\/handbook/ }).click();
  await panel.getByRole("button", { name: "Add", exact: true }).click();
  await save(page, 2);

  expect(await stored(page, id)).toMatchObject({
    resources: [{ connection, uri: "team://handbook" }],
  });
});

test("publish a server's prompt and take a node's instructions from it: no JSON typed", async ({
  page,
  request,
}) => {
  test.skip(!URL_FOR_API, "set E2E_TEAM_TOOL_URL to run against the team tool stub");
  test.slow();
  const stamp = Date.now();
  const connection = `e2e-prompt-${stamp}`;
  const prompt = `e2e-review-${stamp}`;
  const id = `e2e-mcp-prompt-${stamp}`;
  await connect(page, connection);
  await createWorkflow(request, workflow(id));

  await page.goto(`/tools/connections/${connection}`);
  await page.getByRole("tab", { name: /^Prompts/ }).click();
  await page.getByRole("button", { name: "Publish as team prompt" }).click();
  const sheet = page.getByTestId("capture-sheet");
  await expect(sheet.getByRole("textbox", { name: "Instructions" })).toHaveValue(/\{\{area\}\}/);
  await sheet.getByRole("textbox", { name: "Id" }).fill(prompt);
  await sheet.getByRole("button", { name: "Save as draft" }).click();
  await sheet.getByRole("button", { name: "Publish v1" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Publish v1" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);

  await page.goto(`/workflows/${id}`);
  const panel = await panelOf(page, "writer");
  await panel.getByRole("radio", { name: "Team prompt" }).click();
  await panel.getByRole("combobox", { name: "Prompt" }).selectOption(prompt);
  await panel.getByRole("textbox", { name: /^area/ }).fill("docs");
  await expect(panel.getByRole("region", { name: "Preview" })).toContainText("docs");
  await save(page, 2);

  const node = await stored(page, id);
  expect(node.instructions).toBeUndefined();
  expect(node.instructions_from).toEqual({ prompt, version: 1, arguments: { area: "docs" } });
  await page.goto(`/tools/prompts/${prompt}?tab=used-by`);
  await expect(page.getByRole("list", { name: "Workflows that use it" })).toContainText(id);
});

test("Activity names the resource read and the team prompt", async ({ page, request }) => {
  // The run is stored but its events are served by the page: what is checked is the console.
  const runId = await startRun(request, [WRITER], "E2E MCP activity");
  const origin = new URL(apiURL).origin;
  const args = (uri: string) => ({ connection: "docs", uri });
  const read = (uri: string, code = "ok") =>
    ["resource_read", { ...args(uri), code, bytes: 9, ms: 4, cut: false }] as const;
  const call = (id: string, uri: string) =>
    ["tool_call", { call_id: id, name: "resources.read", arguments: args(uri) }] as const;
  const result = (id: string, error = false) =>
    ["tool_result", { call_id: id, output: "x", is_error: error }] as const;
  const events = [
    ["run_started", { workflow_name: "E2E MCP activity" }],
    [
      "node_started",
      {
        resources: [{ connection: "docs", uri_template: "docs://{page}" }],
        prompt: { id: "review-change", version: 3 },
      },
    ],
    // Copilot writes the read before its call, Claude after it.
    read("docs://guide"),
    call("c1", "docs://guide"),
    result("c1"),
    call("c2", "docs://secret"),
    read("docs://secret", "resource_not_granted"),
    result("c2", true),
    ["message", { text: "Done." }],
    ["node_completed", {}],
    ["run_completed", {}],
  ] as const;
  const body = events
    .map(([type, payload], i) => {
      const nodeId = type.startsWith("run_") ? null : "writer";
      const event = { ...runEvent(i + 1, type, payload), run_id: runId, node_id: nodeId };
      return `event: ${type}\ndata: ${JSON.stringify(event)}\n\n`;
    })
    .join("");
  await page.route(
    (url) => url.origin === origin && url.pathname === `/runs/${runId}/events`,
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "access-control-allow-origin": "*" },
        body,
      }),
  );
  await page.route(
    (url) => url.origin === origin && url.pathname === `/runs/${runId}`,
    async (route) => {
      const response = await route.fetch();
      const run = (await response.json()) as Record<string, unknown>;
      await route.fulfill({ response, json: { ...run, status: "completed" } });
    },
  );

  await page.goto(`/runs/${runId}?step=writer&tab=activity`);
  const note = page.getByTestId("prompt-note").filter({ visible: true });
  await expect(note).toContainText("review-change");
  await expect(note).toContainText("v3");
  // Once the whole stream is drawn: a block opened earlier closes again.
  await expect(
    page.getByText("Done.", { exact: true }).filter({ visible: true }).first(),
  ).toBeVisible();
  const block = page.getByRole("button", { name: /^Read 2 resources/ });
  await expect(async () => {
    await block.click();
    await expect(page.getByTestId("tool-call").filter({ visible: true })).toHaveCount(2, {
      timeout: 2000,
    });
  }).toPass();
  const calls = page.getByTestId("tool-call").filter({ visible: true });
  await expect(calls.nth(0)).toContainText("Read docs://guide from docs");
  await expect(calls.nth(1)).toContainText("docs://secret from docs · not granted");
  await expect(page.getByTestId("resource-read")).toHaveCount(0);
});

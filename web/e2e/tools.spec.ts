import { spawn, type ChildProcess } from "node:child_process";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { createWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 15.7: a tech lead adds a connection, defines, tests and publishes an HTTP tool from the
 * Tools page, and grants it to an agent node from the side panel, with no JSON typed.
 *
 * It needs the team service (`scripts/dev/team_tool_stub.py`) and a stack whose api and worker
 * can reach it: set `E2E_TEAM_TOOL_URL` to the address the api sees (for compose on Docker
 * Desktop, `http://host.docker.internal:8765`) and `USER_TOOLS_ALLOWED_NETWORKS` on the stack to
 * cover it. The spec starts the stub itself on that URL's port. Without the URL it is skipped. */

const TOKEN = "e2e-team-token";
const URL_FOR_API = process.env.E2E_TEAM_TOOL_URL;

let stub: ChildProcess | undefined;

test.beforeAll(async () => {
  if (!URL_FOR_API) return;
  const port = new URL(URL_FOR_API).port || "8765";
  stub = spawn("uv", ["run", "python", "scripts/dev/team_tool_stub.py", "--port", port], {
    cwd: path.resolve(__dirname, "../.."),
    env: { ...process.env, TEAM_TOOL_TOKEN: TOKEN },
    stdio: "ignore",
  });
  // Wait until it answers on this machine.
  const local = `http://127.0.0.1:${port}/received`;
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(local, { headers: { authorization: `Bearer ${TOKEN}` } });
      if (r.status < 500) return;
    } catch {
      /* not up yet */
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error("the team tool stub did not start");
});

test.afterAll(() => {
  // `uv run` starts the stub as its child: on Windows, killing `uv` alone leaves the stub bound.
  if (stub?.pid && process.platform === "win32") {
    spawn("taskkill", ["/pid", String(stub.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    stub?.kill();
  }
});

test("add a connection, define, test and publish a tool, grant it to an agent: no JSON typed", async ({
  page,
  request,
}) => {
  test.skip(!URL_FOR_API, "set E2E_TEAM_TOOL_URL to run against the team tool stub");
  test.slow();
  const stamp = Date.now();
  const connectionId = `e2e-team-${stamp}`;
  const toolId = `owner_${stamp}`;

  // 1. Add the connection.
  await page.goto("/tools?tab=connections");
  await page.getByRole("button", { name: "Add connection" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add connection" });
  await dialog.getByLabel("Id").fill(connectionId);
  await dialog.getByLabel("Name").fill("E2E team service");
  await dialog.getByLabel("Base URL").fill(URL_FOR_API!);
  await dialog.getByLabel("Authentication").selectOption("bearer");
  await dialog.getByLabel("Secret").fill(TOKEN);
  await dialog.getByRole("button", { name: "Add connection" }).click();
  const card = page.getByText(connectionId).first();
  await expect(card).toBeVisible();
  await expect(page.getByText(/Secret set/).first()).toBeVisible();

  // 2. Define the tool with the field builder.
  await page.goto("/tools?new=1");
  const sheet = page.getByRole("dialog");
  await sheet.getByLabel("Tool id").fill(toolId);
  await sheet.getByLabel("Connection").selectOption(connectionId);
  await sheet.getByLabel("Path").fill("/owner");
  await sheet
    .getByLabel(/^Description/)
    .first()
    .fill("Who owns a path of the repo.");
  for (const question of ["Reads private data", "Reads untrusted content", "Sends data out"]) {
    const answer = question === "Reads private data" ? "Yes" : "No";
    await sheet
      .getByRole("group", { name: new RegExp(question) })
      .getByText(answer, { exact: true })
      .click();
  }
  await sheet.getByRole("button", { name: "Add field" }).first().click();
  await sheet.getByLabel("Field 1 name").fill("path");
  await sheet.getByLabel("Field 1 description").fill("A path in the repo.");
  await sheet.getByLabel("Field 1: Required").check();
  await sheet.getByRole("button", { name: "Save draft" }).click();

  // 3. Test it.
  await expect(page).toHaveURL(new RegExp(`/tools/${toolId}$`));
  await page.getByRole("tab", { name: "Test" }).click();
  await page.getByLabel(/path/i).first().fill("docs");
  await page.getByRole("button", { name: "Run test" }).click();
  await expect(page.getByText("team-docs").first()).toBeVisible({ timeout: 30_000 });

  // 4. Publish it.
  await page.getByRole("button", { name: "Publish" }).first().click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: /^Publish v1/ })
    .click();
  await expect(page.getByText("Published").first()).toBeVisible();

  // 5. Grant it to an agent node from the side panel.
  const workflowId = `e2e-tools-${stamp}`;
  await createWorkflow(request, {
    spec_version: "0",
    id: workflowId,
    name: "E2E team tool",
    root: {
      type: "sequence",
      id: "main",
      steps: [{ type: "agent", id: "lookup", role: "Lookup", instructions: "Find the owner." }],
    },
  });
  await page.goto(`/workflows/${workflowId}`);
  await page.getByRole("button", { name: "Edit parameters of lookup" }).click();
  const panel = page.getByTestId("node-panel").filter({ visible: true });
  await panel.getByLabel(`custom.${toolId}`).check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("builder-status")).toContainText("Version 2");

  // 6. The stored workflow pins it and validates with no issue.
  const stored = await request.get(`${apiURL}/workflows/${workflowId}`, {
    params: { workspace_id: e2eWorkspaceId() },
  });
  const { spec } = (await stored.json()) as { spec: Record<string, unknown> };
  expect(spec.custom_tools).toEqual([{ id: toolId, version: 1 }]);
  const checked = await request.post(`${apiURL}/workflows/${workflowId}/validate`, {
    data: { workflow: spec, workspace_id: e2eWorkspaceId() },
  });
  const body = (await checked.json()) as { valid: boolean; issues: unknown[] };
  expect(body.issues).toEqual([]);
  expect(body.valid).toBe(true);
});

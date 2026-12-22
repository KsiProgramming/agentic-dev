import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import path from "node:path";

import { expect, test } from "@playwright/test";

/** Roadmap 15.8, its "Done when": a tech lead adds an MCP connection, lists its tools, resources
 * and prompts, reads a resource, renders a prompt, tries a tool and makes a team tool from it,
 * with no JSON typed; Ping answers with its latency and the History shows those requests with
 * their responses.
 *
 * Like `tools.spec.ts` it needs the team service and a stack that can reach it
 * (`E2E_TEAM_TOOL_URL`, `USER_TOOLS_ALLOWED_NETWORKS`); without the URL it is skipped. It starts
 * its own stub one port above the URL's, so the two specs can run side by side. */

const TOKEN = "e2e-team-token";
const URL_FOR_API = process.env.E2E_TEAM_TOOL_URL;

const port = () => Number(new URL(URL_FOR_API!).port || "8765") + 1;
const local = (route: string) => `http://127.0.0.1:${port()}${route}`;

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
      const r = await fetch(local("/received"));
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
    // Waited for: the worker exits right after this hook.
    spawnSync("taskkill", ["/pid", String(stub.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    stub?.kill();
  }
});

test("explore an MCP server and make a team tool from it: no JSON typed", async ({ page }) => {
  test.skip(!URL_FOR_API, "set E2E_TEAM_TOOL_URL to run against the team tool stub");
  test.slow();
  const stamp = Date.now();
  const connectionId = `e2e-mcp-${stamp}`;
  const url = new URL(URL_FOR_API!);
  url.port = `${port()}`;
  url.pathname = "/mcp";

  // Enter from the Tools page's own button: saving the server opens it.
  await page.goto("/tools");
  const dialog = page.getByRole("dialog", { name: "Add connection" });
  // A click before the page has hydrated does nothing: click until the dialog is there.
  await expect(async () => {
    await page.getByRole("button", { name: "Explore MCP server" }).click();
    await expect(dialog).toBeVisible({ timeout: 2000 });
  }).toPass();
  await expect(dialog.getByLabel("Kind")).toHaveValue("mcp");
  await expect(dialog.getByLabel("Authentication")).toHaveValue("none");
  await dialog.getByLabel("Id").fill(connectionId);
  await dialog.getByLabel("Name").fill(`E2E MCP ${stamp}`);
  await dialog.getByLabel("Base URL").fill(url.toString());
  await dialog.getByLabel("Authentication").selectOption("bearer");
  await dialog.getByLabel("Secret").fill(TOKEN);
  await dialog.getByRole("button", { name: "Add connection" }).click();
  const explorer = new RegExp(`/tools/connections/${connectionId}$`);
  await expect(page).toHaveURL(explorer);
  // Back leads to the connections with no dialog left open; its card opens the server again.
  await page.goBack();
  await expect(page).toHaveURL(/\/tools\?tab=connections$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("link", { name: `Explore E2E MCP ${stamp}` }).click();
  await expect(page).toHaveURL(explorer);

  const tab = (name: RegExp) => page.getByRole("tab", { name });
  const pane = () => page.getByRole("tabpanel").filter({ visible: true });
  await expect(pane()).toContainText("Team service");
  await expect(pane()).toContainText("Ask who owns a path before changing it.");

  // The three lists.
  await tab(/^Tools/).click();
  for (const name of ["lookup_owner", "post_release_note", "review_time", "review_plan"]) {
    await expect(pane().getByRole("button", { name: new RegExp(`^${name}`) })).toBeVisible();
  }
  await tab(/^Resources/).click();
  for (const name of ["handbook", "owners", "logo", "owner_of_area"]) {
    await expect(pane().getByRole("button", { name: new RegExp(`^${name}`) })).toBeVisible();
  }
  await tab(/^Prompts/).click();
  await expect(pane().getByRole("button", { name: /^review_change/ })).toBeVisible();

  // Read a resource, by URI and by template.
  await tab(/^Resources/).click();
  await pane()
    .getByRole("button", { name: /^handbook/ })
    .click();
  await pane().getByRole("button", { name: "Read" }).click();
  await expect(pane().getByTestId("untrusted-markdown")).toContainText("Ask the owner");
  await pane()
    .getByRole("button", { name: /^owner_of_area/ })
    .click();
  await pane().getByLabel("area").fill("docs");
  await pane().getByRole("button", { name: "Read" }).click();
  await expect(pane().getByRole("region", { name: "Resource content" })).toContainText("team-docs");

  // Render a prompt with its argument.
  await tab(/^Prompts/).click();
  await pane().getByLabel("area", { exact: true }).fill("docs");
  // The console's English, already filled in.
  await expect(pane().getByLabel(/^lang/)).toHaveValue("en");
  await pane().getByRole("button", { name: "Render" }).click();
  await expect(pane().getByRole("region", { name: "Rendered messages" })).toContainText(
    "Review the change to docs for correctness. team-docs owns it. Answer in en.",
  );

  // Try a read-only tool with a number, then one the server does not call read-only.
  await tab(/^Tools/).click();
  await pane()
    .getByRole("button", { name: /^review_time/ })
    .click();
  await pane().getByLabel("Lines").fill("25");
  await pane()
    .getByLabel(/^Minutes per line/)
    .fill("0.4");
  await pane().getByRole("button", { name: "Run" }).click();
  await expect(pane().getByTestId("test-result")).toContainText("The call succeeded");
  await expect(pane().getByTestId("test-result")).toContainText("10");
  await pane()
    .getByRole("button", { name: /^lookup_owner/ })
    .click();
  await pane().getByLabel("Path").fill("docs");
  await pane().getByRole("button", { name: "Run" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Run tool" }).click();
  await expect(pane().getByTestId("test-result")).toContainText("team-docs");

  // A nested form, no JSON typed: a list of files and a date in, a table and the JSON out.
  await pane()
    .getByRole("button", { name: /^review_plan/ })
    .click();
  await pane().getByLabel("Path").fill("docs/a.md");
  await pane().getByLabel("Lines").fill("40");
  await pane().getByRole("button", { name: "Add to Files" }).click();
  await pane().getByLabel("Path").nth(1).fill("api/b.py");
  await pane().getByLabel("Lines").nth(1).fill("10");
  await pane().getByLabel(/^Due/).fill("2026-12-31");
  // A nested object, off until added: `Optional[Reviewer] = None` on the server.
  await pane().getByRole("button", { name: "Add Reviewer" }).click();
  await pane().getByLabel("Name", { exact: true }).fill("Ada");
  await pane().getByRole("button", { name: "Run" }).click();
  const answer = pane().getByTestId("test-result");
  await expect(answer).toContainText("The call succeeded");
  await expect(answer.getByRole("tab", { name: "Rendered" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(answer.getByRole("table")).toContainText("team-platform");
  await expect(answer).toContainText("Ada (platform)");
  await answer.getByRole("tab", { name: "JSON" }).click();
  await expect(answer.getByRole("group", { name: "JSON" })).toContainText('"team-docs"');
  await answer.getByRole("tab", { name: "Rendered" }).click();

  // Ping.
  await page.getByRole("button", { name: "Ping" }).click();
  await expect(page.getByText(/answered in \d[\d,]* ms/)).toBeVisible();

  // The History holds each of those requests with its response.
  await tab(/^History/).click();
  for (const method of [
    "tools/list",
    "resources/list",
    "prompts/list",
    "resources/read",
    "prompts/get",
    "tools/call",
  ]) {
    await pane()
      .getByRole("button", { name: new RegExp(`^${method}`) })
      .first()
      .click();
    await expect(pane().getByText("Response", { exact: true })).toBeVisible();
    // JsonView shows keys unquoted.
    await expect(pane()).toContainText(/result: \{/);
  }
  await expect(page.locator("body")).not.toContainText(TOKEN);

  // A list change sent between requests arrives, and the list is read again only when asked.
  const announced = await fetch(local("/announce"), {
    method: "POST",
    headers: { authorization: `Bearer ${TOKEN}` },
  });
  expect(announced.status).toBe(200);
  await tab(/^Notifications/).click();
  await expect(pane()).toContainText("notifications/tools/list_changed");
  await tab(/^Tools/).click();
  await expect(pane().getByText("The server says its tools changed.")).toBeVisible();
  await pane().getByRole("button", { name: "Refresh" }).click();
  await expect(pane().getByText("The server says its tools changed.")).toHaveCount(0);

  // Make a team tool from it: the three legs are answered, nothing else is typed.
  await pane()
    .getByRole("button", { name: /^lookup_owner/ })
    .click();
  await pane().getByRole("button", { name: "Make a team tool" }).click();
  const sheet = page.getByRole("dialog", { name: "Make a team tool" });
  await expect(sheet.getByLabel("Connection")).toHaveValue(connectionId);
  await expect(sheet.getByLabel("Server tool")).toHaveValue("lookup_owner");
  const toolId = `owner_${stamp}`;
  await sheet.getByLabel("Tool id").fill(toolId);
  for (const question of ["Reads private data", "Reads untrusted content", "Sends data out"]) {
    await sheet
      .getByRole("group", { name: new RegExp(question) })
      .getByText("No", { exact: true })
      .click();
  }
  await sheet.getByRole("button", { name: "Save draft" }).click();
  await expect(page).toHaveURL(new RegExp(`/tools/${toolId}$`));

  // The nested tool as a team tool: the Test panel draws the same form and the same two views.
  await page.goto(`/tools/connections/${connectionId}`);
  await tab(/^Tools/).click();
  await pane()
    .getByRole("button", { name: /^review_plan/ })
    .click();
  await pane().getByRole("button", { name: "Make a team tool" }).click();
  const planId = `plan_${stamp}`;
  await sheet.getByLabel("Tool id").fill(planId);
  for (const question of ["Reads private data", "Reads untrusted content", "Sends data out"]) {
    await sheet
      .getByRole("group", { name: new RegExp(question) })
      .getByText("No", { exact: true })
      .click();
  }
  await sheet.getByRole("button", { name: "Save draft" }).click();
  await expect(page).toHaveURL(new RegExp(`/tools/${planId}$`));
  // The explorer's page stays in the DOM, hidden.
  const shown = { visible: true };
  await page.getByRole("tab", { name: "Test" }).filter(shown).click();
  await page.getByLabel("Path").filter(shown).fill("web/c.ts");
  await page.getByLabel("Lines").filter(shown).fill("5");
  await page.getByRole("button", { name: "Run test" }).click();
  const tested = page.getByTestId("test-result").filter(shown);
  await expect(tested).toContainText("The call succeeded");
  await expect(tested.getByRole("table")).toContainText("team-frontend");
  await tested.getByRole("tab", { name: "JSON" }).click();
  await expect(tested.getByRole("group", { name: "JSON" })).toContainText('"team-frontend"');
});

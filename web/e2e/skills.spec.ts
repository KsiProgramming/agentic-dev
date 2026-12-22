import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page, type TestInfo } from "@playwright/test";

import { runEvent } from "../src/runs/testing";

import { startRun, WRITER } from "./runs";
import { createWorkflow, getWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 15.6: a tech lead imports and publishes a skill from the Skills page, attaches it to
 * an agent node from the side panel, moves the node to a new version, and a run's Activity names
 * the skill and version the agent loaded. No outside service is needed. */

function skillFolder(info: TestInfo, name: string): string {
  const dir = info.outputPath(name);
  mkdirSync(path.join(dir, "references"), { recursive: true });
  writeFileSync(
    path.join(dir, "SKILL.md"),
    `---\nname: ${name}\ndescription: How the team writes a module brief.\n---\n\nStart with MARKER-ONE.\n`,
  );
  writeFileSync(path.join(dir, "references", "template.md"), "## Purpose\n");
  return dir;
}

interface Stored {
  root: { steps: { skills?: unknown; tools?: string[] }[] };
}

async function panelOf(page: Page, node: string) {
  await page.getByRole("button", { name: `Edit parameters of ${node}` }).click();
  return page.getByTestId("node-panel").filter({ visible: true });
}

async function save(page: Page, version: number) {
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("builder-status")).toContainText(`Version ${version}`);
}

test("import, publish, attach, grant, edit, compare, publish v2, use it: no JSON typed", async ({
  page,
  request,
}, info) => {
  test.slow();
  const stamp = Date.now();
  const skill = `e2e-brief-${stamp}`;
  const workflowId = `e2e-skills-${stamp}`;

  // 1. Import the folder.
  await page.goto("/skills");
  await page.getByRole("button", { name: "Import skill" }).first().click();
  const sheet = page.getByTestId("import-sheet");
  await sheet.getByLabel("Skill folder").setInputFiles(skillFolder(info, skill));
  const rows = sheet.getByRole("list", { name: "Files to import" });
  await expect(rows).toContainText("references/template.md");
  await sheet.getByLabel("repo.read_file", { exact: true }).check();
  await sheet.getByRole("button", { name: "Import skill" }).click();
  await expect(page).toHaveURL(new RegExp(`/skills/${skill}`));
  await expect(page.getByText("Draft").first()).toBeVisible();

  // 2. Publish it.
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Publish v1" }).click();
  await expect(page.getByText("Published", { exact: true }).first()).toBeVisible();

  // 3. Attach it to an agent node and grant the tool it needs.
  await createWorkflow(request, {
    spec_version: "0",
    id: workflowId,
    name: "E2E skills",
    root: {
      type: "sequence",
      id: "main",
      steps: [{ type: "agent", id: "writer", role: "Writer", instructions: "Write the brief." }],
    },
  });
  await page.goto(`/workflows/${workflowId}`);
  let panel = await panelOf(page, "writer");
  await panel.getByLabel(skill, { exact: true }).check();
  await panel.getByRole("button", { name: "Grant 1 tool" }).click();
  await expect(panel.getByRole("button", { name: "Grant 1 tool" })).toHaveCount(0);
  await save(page, 2);
  let stored = (await getWorkflow(request, workflowId)).spec as unknown as Stored;
  expect(stored.root.steps[0]!.skills).toEqual([{ id: skill, version: 1 }]);
  expect(stored.root.steps[0]!.tools).toEqual(["repo.read_file"]);
  const checked = await request.post(`${apiURL}/workflows/${workflowId}/validate`, {
    data: { workflow: stored, workspace_id: e2eWorkspaceId() },
  });
  expect(((await checked.json()) as { issues: unknown[] }).issues).toEqual([]);

  // 4. Edit it as version 2; every other file is kept.
  await page.goto(`/skills/${skill}`);
  await page.getByRole("button", { name: "Edit as new version" }).click();
  const edit = page.getByTestId("edit-sheet");
  await edit.getByRole("textbox", { name: "Instructions" }).fill("Start with MARKER-TWO.\n");
  await edit.getByRole("button", { name: "Save as new version" }).click();
  await expect(page).toHaveURL(/version=2/);
  const file = await request.get(`${apiURL}/skills/${skill}/files/references%2Ftemplate.md`, {
    params: { workspace_id: e2eWorkspaceId(), version: 2 },
  });
  expect(await file.text()).toBe("## Purpose\n");

  // 5. Compare the two and publish v2.
  await page.getByRole("tab", { name: "Compare" }).click();
  await expect(page.locator(".monaco-diff-editor").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".monaco-diff-editor").first()).toContainText("MARKER-ONE");
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Publish v2" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);

  // 6. The node keeps v1 until it is told to use v2.
  await page.goto(`/workflows/${workflowId}`);
  panel = await panelOf(page, "writer");
  await expect(panel.getByText("v1 pinned · v2 available")).toBeVisible();
  await panel.getByRole("button", { name: "Use v2" }).click();
  await save(page, 3);
  stored = (await getWorkflow(request, workflowId)).spec as unknown as Stored;
  expect(stored.root.steps[0]!.skills).toEqual([{ id: skill, version: 2 }]);

  // 7. The skill says who uses it.
  await page.goto(`/skills/${skill}?tab=used-by`);
  const uses = page.getByRole("list", { name: "Workflows that use it" });
  await expect(uses).toContainText(workflowId);
  await expect(uses).toContainText("v2 pinned");
});

test("Activity names the skill and version the agent loaded", async ({ page, request }) => {
  // The run is stored but its events are served by the page: what is checked is the console.
  const runId = await startRun(request, [WRITER], "E2E skills activity");
  const origin = new URL(apiURL).origin;
  const events = [
    ["run_started", { workflow_name: "E2E skills activity" }],
    ["node_started", { skills: [{ id: "module-brief", version: 2 }] }],
    // Copilot writes the load before its call.
    [
      "skill_loaded",
      { skill: "module-brief", version: 2, path: "SKILL.md", tool: "skills.load", cut: false },
    ],
    ["tool_call", { call_id: "c1", name: "skills.load", arguments: { name: "module-brief" } }],
    ["tool_result", { call_id: "c1", output: "body", is_error: false }],
    [
      "tool_call",
      {
        call_id: "c2",
        name: "skills.read_file",
        arguments: { name: "module-brief", path: "references/template.md" },
      },
    ],
    [
      "skill_loaded",
      {
        skill: "module-brief",
        version: 2,
        path: "references/template.md",
        tool: "skills.read_file",
        cut: true,
      },
    ],
    ["tool_result", { call_id: "c2", output: "## Purpose", is_error: false }],
    ["message", { text: "The brief." }],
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
  const note = page.getByTestId("skills-note").filter({ visible: true });
  await expect(note).toContainText("module-brief");
  await expect(note).toContainText("v2");
  await expect(note).not.toContainText("not loaded");
  await page
    .getByTestId("work-block")
    .filter({ visible: true })
    .getByRole("button")
    .first()
    .click();
  await expect(page.getByText("Loaded 1 skill, read 1 skill file").first()).toBeVisible();
  await page
    .getByTestId("tool-group")
    .filter({ visible: true })
    .getByRole("button")
    .first()
    .click();
  const calls = page.getByTestId("tool-call").filter({ visible: true });
  await expect(calls.nth(0)).toContainText("Loaded the skill module-brief v2");
  await expect(calls.nth(1)).toContainText("Read references/template.md of module-brief v2 (cut)");
  await expect(page.getByTestId("skill-load")).toHaveCount(0);
});

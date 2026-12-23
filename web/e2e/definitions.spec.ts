import { expect, test, type Page } from "@playwright/test";

import { skillFile, toolFile } from "./definitions";
import { createWorkflow } from "./workflows";

/** Roadmap 15.5: a Markdown file becomes a draft that a person checks in the usual form and
 * saves. The stack's fake drafting agent reads the file; no outside service is needed. */

async function upload(page: Page, name: string, content: string) {
  await page
    .getByLabel("Markdown file: Markdown file")
    .setInputFiles({ name, mimeType: "text/markdown", buffer: Buffer.from(content) });
  await page.getByRole("button", { name: "Draft from this file" }).click();
}

test("a file becomes a tool draft, filled in the form and saved", async ({ page }) => {
  test.slow();
  const stamp = Date.now();
  const toolId = `owner_${stamp}`;
  const base = `https://defs-${stamp}.e2e.example`;

  await page.goto("/tools");
  await page.getByRole("button", { name: "Draft from a file" }).click();
  await upload(page, "service.md", toolFile(stamp, base));
  await expect(page).toHaveURL(/\/tools\/drafts\//);
  await expect(page.getByTestId("drafted-tool")).toHaveCount(1, { timeout: 60_000 });
  await expect(page.getByRole("list", { name: "Cannot be a tool" })).toContainText(
    "Only a POST endpoint can be a team tool.",
  );

  await page.getByRole("button", { name: `Open in form: custom.${toolId}` }).click();
  const sheet = page.getByTestId("definition-sheet");
  await expect(sheet.getByLabel("Path")).toHaveValue(`/owner_${stamp}`);
  await expect(sheet.getByRole("list", { name: "Fields not found in the file" })).toContainText(
    "team_hint",
  );

  // No connection matches this address: add it from the form, with the file's URL filled in.
  await sheet.getByRole("button", { name: "Add connection" }).click();
  const dialog = page.getByRole("dialog", { name: "Add connection" });
  await expect(dialog.getByLabel("Base URL")).toHaveValue(base);
  await dialog.getByLabel("Id").fill(`defs-${stamp}`);
  await dialog.getByLabel("Name").fill("E2E drafted service");
  await dialog.getByLabel("Secret").fill("e2e-not-a-real-token");
  await dialog.getByRole("button", { name: "Add connection" }).click();
  await expect(sheet.getByLabel("Connection")).toHaveValue(`defs-${stamp}`);

  await sheet
    .getByLabel("Description", { exact: true })
    .fill("Says which team owns a path. Edited by hand.");

  // Nothing about safety is answered, and saving waits for every answer.
  await sheet.getByRole("button", { name: "Save draft" }).click();
  await expect(sheet.getByText("Answer yes or no.")).toHaveCount(4);
  for (const question of [
    "Does it write?",
    "Reads private data",
    "Reads untrusted content",
    "Sends data out",
  ]) {
    await sheet.getByRole("group", { name: question }).getByText("No", { exact: true }).click();
  }
  await sheet.getByRole("button", { name: "Save draft" }).click();
  await expect(sheet).toBeHidden();
  await expect(page.getByTestId("drafted-tool")).toContainText("Saved as");
  await page.getByRole("link", { name: `custom.${toolId}` }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(`custom.${toolId}`);

  // "Edited and published from the form" (roadmap 15.5).
  await page.getByRole("button", { name: "Publish" }).first().click();
  const confirm = page.getByRole("alertdialog").or(page.getByRole("dialog"));
  await confirm.getByRole("button", { name: /^Publish/ }).click();
  await expect(page.getByText("Published").first()).toBeVisible();
  await expect(
    page.getByText("Says which team owns a path. Edited by hand.").first(),
  ).toBeVisible();
});

test("a file becomes a skill draft, edited and saved", async ({ page }) => {
  test.slow();
  const stamp = Date.now();
  const skill = `e2e-guide-${stamp}`;

  await page.goto("/skills");
  await page.getByRole("button", { name: "Draft from a file" }).click();
  await upload(page, "guide.md", skillFile(stamp));
  await expect(page).toHaveURL(/\/skills\/drafts\//);
  await expect(page.getByTestId("drafted-skill")).toContainText(skill, { timeout: 60_000 });

  await page.getByRole("button", { name: "Open in form" }).click();
  const sheet = page.getByTestId("edit-sheet");
  await expect(sheet.getByLabel("Name")).toHaveValue(skill);
  await sheet.getByLabel("Description").fill("Use when writing the team's guide.");
  await sheet.getByRole("button", { name: "Save draft" }).click();
  await expect(sheet).toBeHidden();
  await expect(page.getByTestId("drafted-skill")).toContainText("Saved as");
  await page.getByRole("link", { name: skill }).click();
  await expect(page).toHaveURL(new RegExp(`/skills/${skill}`));
});

test("a file fills the publish sheet of a workflow", async ({ page, request }) => {
  test.slow();
  const stamp = Date.now();
  const id = `e2e-filled-${stamp}`;
  await createWorkflow(request, {
    spec_version: "0",
    id,
    name: "E2E filled",
    root: {
      type: "sequence",
      id: "main",
      steps: [{ type: "tool", id: "lint", tool: "scan.lint", args: { path: "src" } }],
    },
  });

  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Publish as template" }).click();
  const sheet = page.getByTestId("publish-template-sheet");
  await sheet.getByRole("button", { name: "Fill from a file" }).click();
  await upload(page, "flow.md", `# Lint a folder ${stamp}\n\nPeople change the folder.\n`);
  await expect(sheet.getByLabel("Name", { exact: true })).toHaveValue(`Lint a folder ${stamp}`, {
    timeout: 60_000,
  });
  await expect(sheet.getByRole("group", { name: "Parameter 1" })).toBeVisible();
  await sheet.getByRole("button", { name: "Publish template" }).click();
  await expect(sheet).toBeHidden();
});

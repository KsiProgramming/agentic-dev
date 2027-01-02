import { expect, test, type Page } from "@playwright/test";

import { askDraft, finishedDraft } from "./architect";
import { workflowWithProposal } from "./chat";
import { DOCS_DEMO, ensureJiraTrigger, pretendConnections } from "./connections";
import {
  apiURL,
  COMBINE,
  DOCS_DEMO_URL,
  evidencePack,
  judgedEvidencePack,
  FAILING,
  REPO_WRITER,
  REPEATER,
  REPO_READER,
  startReviewRun,
  startRun,
  GATE,
  MAP,
  SCANS,
  TYPED_READER,
  TYPED_WRITER,
  withEvidence,
  PLANS_WITH_RECORD,
  withPlans,
  withRecordEvent,
  WRITER,
} from "./runs";
import { ensureShownMcp, mockExplorer } from "./explorer-mock";
import { mockCapture, shownWorkflow, ensureShownPrompt } from "./prompts";
import { ensureShownSkill } from "./skills";
import { readyDraft } from "./definitions";
import { ensureShownTool } from "./tools";
import { createWorkflow, publishedTemplate, workflowFromTemplate } from "./workflows";
import { gatedWorkflow } from "./gate";
import { mockEditShare } from "./edit-share-mock";
import { emptyEvals, failingEvals, THIRTY_ID, thirtyVersions } from "./evals-mock";
import { mockWhyGate, WHY_RUN } from "./why-mock";

/** Every page renders in the shell with no horizontal page scroll (roadmap 2.2), and the main
 * nav is reachable: full sidebar from 1280 px, icon rail from 1024 px, a drawer below that. */

async function expectNoHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow, "page is wider than the viewport").toBeLessThanOrEqual(0);
}

async function expectNavReachable(page: Page) {
  const width = page.viewportSize()!.width;
  const sidebar = page.getByRole("complementary", { name: "Sidebar" });
  const menuButton = page.getByRole("button", { name: "Open navigation" });
  if (width >= 1024) {
    await expect(sidebar.getByRole("link", { name: "Runs" })).toBeVisible();
    await expect(menuButton).toBeHidden();
    // The rail shows icons only; the full sidebar shows the labels.
    const label = sidebar.getByText("Templates", { exact: true });
    if (width >= 1280) await expect(label).toBeVisible();
    else await expect(label).toHaveClass(/sr-only/);
  } else {
    await expect(sidebar).toBeHidden();
    await menuButton.click();
    const drawer = page.getByRole("dialog", { name: "Navigation" });
    await expect(drawer.getByRole("link", { name: "Runs" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    await expect(menuButton).toBeFocused();
  }
}

/** Kept as a CI artifact (`layout-screenshots`) for review, not compared pixel by pixel. At
 * 375 px each screen is also taken in dark (`<name>-dark`): a PR that changes a screen attaches
 * its 1440 px light and 375 px dark views (design-language.md → How this is checked). */
async function screenshot(page: Page, name: string) {
  const project = test.info().project.name;
  const path = (suffix = "") => `test-results/screenshots/${project}/${name}${suffix}.png`;
  await page.screenshot({ path: path(), fullPage: true });
  if (project !== "mobile-375") return;
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  await page.screenshot({ path: path("-dark"), fullPage: true });
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).not.toHaveClass(/\bdark\b/);
}

/** A sheet open over the page (a modal dialog): the page behind it, its heading included, is
 * hidden from assistive tech, so only the sheet is checked, once it has finished sliding in. */
async function checkSheetOpen(page: Page, name: string) {
  const sheet = page.getByRole("dialog");
  await expect(sheet).toBeVisible();
  await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
  await expectNoHorizontalScroll(page);
  await screenshot(page, name);
}

async function checkPage(page: Page, name: string) {
  await expect(page.getByTestId("app-shell")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expectNoHorizontalScroll(page);
  await screenshot(page, name);
  await expectNavReachable(page);
}

test("the changes sheet, with the commits and their trailers", async ({ page, request }) => {
  test.setTimeout(150_000);
  const runId = await startRun(
    request,
    [REPO_WRITER, FAILING],
    "E2E commits layout",
    DOCS_DEMO_URL,
  );
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-banner")).toHaveAttribute("data-kind", "failed", {
    timeout: 60_000,
  });
  await page.getByTestId("run-sandbox").getByRole("button", { name: "View changes" }).click();
  await expect(page.getByTestId("commits-list")).toBeVisible({ timeout: 30_000 });
  await checkSheetOpen(page, "run-changes-sheet");
});

test("/ redirects to runs", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/runs$/);
});

test("runs", async ({ page }) => {
  await page.goto("/runs");
  await expect(page.getByRole("navigation", { name: "Views" })).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0); // the list has loaded
  await checkPage(page, "runs");
});

/** A run that fills every column: a long name, a repo and branch, a wait, someone's Copilot and
 * a pull request. Served in place of the list, so it holds whatever the database has. */
const WIDE_RUN = {
  id: "0f8fad5b-d9cb-469f-a165-70867728950e",
  workspace_id: "00000000-0000-0000-0000-000000000001",
  status: "waiting",
  workflow: {
    id: "wide",
    name: "Audit and document every service of the platform 1798467703096",
    version: 1,
  },
  repo: { url: "https://github.com/a-long-organisation-name/a-long-repository-name" },
  branch: "agent/release-candidate-2027-first-quarter",
  created_at: new Date().toISOString(),
  started_at: new Date().toISOString(),
  trigger: "manual",
  provider: "copilot",
  providers: ["claude", "copilot"],
  copilot_login: "a-rather-long-github-login",
  pr_url: "https://github.com/a-long-organisation-name/a-long-repository-name/pull/12345",
  usage: {
    input_tokens: 9_000_000,
    output_tokens: 900_000,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    estimated_usd: 1234.56,
    cost_complete: false,
  },
  active_ms: 45_296_000,
  waiting_ms: 266_400_000,
  measured_at: new Date().toISOString(),
};

test("runs, with a row that fills every column", async ({ page }) => {
  await page.route(
    (url) => url.origin === new URL(apiURL).origin && url.pathname === "/runs",
    async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { items: [WIDE_RUN], next_cursor: null } });
    },
  );
  await page.goto("/runs");
  const row = page.locator(`[data-run-id="${WIDE_RUN.id}"]`).filter({ visible: true });
  await expect(row).toContainText("a-rather-long-github-login");
  await checkPage(page, "runs-wide-row");
  // What is cut keeps its full value.
  await expect(row.getByTitle(WIDE_RUN.workflow.name)).toBeVisible();
});

test("inbox, with a gate under review", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER, GATE], "E2E inbox layout");
  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  await expect(review.getByRole("heading", { name: GATE.title })).toBeVisible({
    timeout: 30_000,
  });
  await checkPage(page, "inbox");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("inbox, a gate that guards three writes", async ({ page, request }) => {
  const runId = await startReviewRun(request, "E2E plans layout");
  await withPlans(page);
  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  await expect(review.getByTestId("write-plan")).toHaveCount(3, { timeout: 30_000 });
  await checkPage(page, "inbox-plans");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("inbox, a gate with the run record item", async ({ page, request }) => {
  const runId = await startReviewRun(request, "E2E record layout");
  await withPlans(page, PLANS_WITH_RECORD);
  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  await expect(review.getByTestId("plan-public-warning")).toBeVisible({ timeout: 30_000 });
  await checkPage(page, "inbox-record");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("run console, a failed run record push", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER], "E2E record failed layout");
  await withRecordEvent(page, "run_record_failed", { code: "push_refused", message: "no" });
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-banner")).toContainText("run record", { timeout: 60_000 });
  await checkPage(page, "run-record-failed");
});

for (const failing of [false, true]) {
  test(`inbox, a gate with ${failing ? "a failing" : "a passing"} evidence pack`, async ({
    page,
    request,
  }) => {
    const runId = await startRun(request, [WRITER, GATE], "E2E evidence layout");
    await withEvidence(page, evidencePack(failing));
    await page.goto(`/inbox?run=${runId}`);
    const review = page.getByTestId("inbox-review").filter({ visible: true });
    await expect(review.getByTestId("evidence")).toBeVisible({ timeout: 30_000 });
    await expect(review.getByText("Tests", { exact: true })).toBeVisible();
    if (failing) {
      await expect(review.getByRole("list", { name: "Failing tests" })).toContainText("sum > adds");
    }
    await checkPage(page, failing ? "inbox-evidence-failing" : "inbox-evidence-passing");
    await request.post(`${apiURL}/runs/${runId}/cancel`);
  });
}

test("inbox, a gate with coverage and criteria in its evidence pack", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER, GATE], "E2E criteria layout");
  await withEvidence(page, judgedEvidencePack());
  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  await expect(review.getByTestId("evidence")).toBeVisible({ timeout: 30_000 });
  await expect(review.getByText("Coverage", { exact: true })).toBeVisible();
  await expect(review.getByRole("list", { name: "Acceptance criteria" })).toContainText("AC-002");
  await expect(review.getByRole("list", { name: "Uncovered lines" })).toContainText("7-9, 12");
  await checkPage(page, "inbox-evidence-criteria");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("evals: the list and a built-in template with a recording open", async ({ page }) => {
  await page.goto("/evals");
  await expect(
    page.locator('[data-eval="template:generate-docs"]').filter({ visible: true }),
  ).toBeVisible();
  await checkPage(page, "evals");
  await page.goto("/evals/templates/audit-codebase");
  const newest = page.getByRole("button", { expanded: false }).filter({ visible: true }).filter({
    hasText: /\d{4}/,
  });
  await newest.first().click();
  await expect(page.locator("[data-case]").filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "evals-template");
});

test("evals: thirty versions, one open", async ({ page }) => {
  await thirtyVersions(page);
  await page.goto(`/evals/workflows/${THIRTY_ID}`);
  await page
    .getByRole("button", { name: "Version 30", exact: true })
    .filter({ visible: true })
    .click();
  await expect(page.locator("[data-case]").filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "evals-thirty-versions");
});

test("evals: nothing to list, and a failed load", async ({ page }) => {
  await emptyEvals(page);
  await page.goto("/evals");
  await expect(page.getByText("No golden cases yet.")).toBeVisible();
  await checkPage(page, "evals-empty");
  await failingEvals(page);
  await page.goto("/evals/templates/generate-docs");
  await expect(page.getByText("The database is unavailable")).toBeVisible({ timeout: 20_000 });
  await checkPage(page, "evals-error");
});

test("templates", async ({ page }) => {
  await page.goto("/templates");
  await expect(page.getByTestId("template-card").first()).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0); // the gallery has loaded
  await checkPage(page, "templates");
});

test("tools: the list, the connections, the definition sheet and a tool", async ({
  page,
  request,
}) => {
  const toolId = await ensureShownTool(request);
  await page.goto("/tools");
  await expect(page.getByText(`custom.${toolId}`).filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "tools");
  await page.goto("/tools?tab=connections");
  await expect(page.getByText("e2e-shown").filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "tools-connections");
  await page.goto(`/tools/${toolId}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(`custom.${toolId}`);
  await checkPage(page, "tool");
  await page.goto("/tools?explore=1");
  await expect(page.getByRole("dialog").getByLabel("Kind")).toHaveValue("mcp");
  await checkSheetOpen(page, "explore-mcp-dialog");
  await page.goto("/tools?new=1");
  await expect(page.getByRole("dialog").getByLabel("Tool id")).toBeVisible();
  await checkSheetOpen(page, "definition-sheet");
});

test("drafts from a file: the sheet, the draft pages and their forms", async ({
  page,
  request,
}) => {
  test.slow(); // five screens, two drafts
  const tools = await readyDraft(request, "tool");
  const skill = await readyDraft(request, "skill");
  await page.goto("/tools?draft=1");
  await expect(page.getByTestId("definition-draft-sheet")).toBeVisible();
  await checkSheetOpen(page, "definition-draft-sheet");
  await page.goto(`/tools/drafts/${tools}`);
  await expect(page.getByTestId("drafted-tool")).toBeVisible();
  await checkPage(page, "tool-draft");
  await page.getByRole("button", { name: /^Open in form/ }).click();
  await expect(
    page.getByTestId("definition-sheet").getByRole("group", { name: "Does it write?" }),
  ).toBeVisible();
  await checkSheetOpen(page, "drafted-tool-sheet");
  await page.goto(`/skills/drafts/${skill}`);
  await expect(page.getByTestId("drafted-skill")).toBeVisible();
  await checkPage(page, "skill-draft");
  await page.getByRole("button", { name: "Open in form" }).click();
  await expect(
    page.getByTestId("edit-sheet").getByRole("textbox", { name: "Instructions" }),
  ).toBeVisible();
  await checkSheetOpen(page, "drafted-skill-sheet");
});

test("team prompts and MCP grants: the list, a prompt, capture and the panel", async ({
  page,
  request,
}) => {
  test.slow(); // five screens
  const { prompt, connection } = await ensureShownPrompt(request);
  await mockCapture(page, connection);
  await page.goto("/tools?tab=prompts");
  await expect(page.getByText(prompt).filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "prompts");
  await page.goto(`/tools/prompts/${prompt}`);
  await expect(page.getByRole("region", { name: "Instructions" })).toBeVisible();
  await checkPage(page, "prompt");
  await page.getByRole("button", { name: "Capture again" }).first().click();
  await expect(
    page.getByTestId("capture-sheet").getByRole("textbox", { name: "Instructions" }),
  ).toBeVisible();
  await checkSheetOpen(page, "capture-sheet");
  await page.goto(`/workflows/${await shownWorkflow(request, "layout")}`);
  await page.getByRole("button", { name: "Edit parameters of writer" }).click();
  const panel = page.getByTestId("node-panel").filter({ visible: true });
  await expect(panel.getByRole("region", { name: "Preview" })).toBeVisible();
  if (page.viewportSize()!.width < 768) await checkSheetOpen(page, "mcp-panel");
  else {
    const overflow = await panel.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(overflow, "the panel scrolls sideways").toBeLessThanOrEqual(0);
    await screenshot(page, "mcp-panel");
  }
});

test("skills: the list, the import sheet, a skill and the picker", async ({ page, request }) => {
  test.slow(); // six screens
  const skill = await ensureShownSkill(request);
  await page.goto("/skills");
  await expect(page.getByText(skill).filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "skills");
  await page.goto("/skills?import=1");
  await expect(page.getByTestId("import-sheet").getByText("Choose a folder")).toBeVisible();
  await checkSheetOpen(page, "skill-import-sheet");
  await page.goto(`/skills/${skill}`);
  await expect(page.getByText("Module brief").first()).toBeVisible();
  await checkPage(page, "skill");
  await page.getByRole("button", { name: "Edit as new version" }).click();
  await expect(
    page.getByTestId("edit-sheet").getByRole("textbox", { name: "Instructions" }),
  ).toBeVisible();
  await checkSheetOpen(page, "skill-edit-sheet");
  await page.goto(`/skills/${skill}?tab=used-by`);
  await expect(page.getByRole("status")).toHaveCount(0);
  await checkPage(page, "skill-used-by");
  const workflowId = `e2e-layout-skills-${Date.now()}`;
  await createWorkflow(request, {
    spec_version: "0",
    id: workflowId,
    name: "E2E layout skills",
    root: {
      type: "sequence",
      id: "main",
      steps: [
        {
          type: "agent",
          id: "writer",
          role: "Writer",
          instructions: "Write.",
          skills: [{ id: skill, version: 1 }],
        },
      ],
    },
  });
  await page.goto(`/workflows/${workflowId}`);
  await page.getByRole("button", { name: "Edit parameters of writer" }).click();
  const panel = page.getByTestId("node-panel").filter({ visible: true });
  await panel.getByRole("button", { name: "Grant 1 tool" }).scrollIntoViewIfNeeded();
  if (page.viewportSize()!.width < 768) await checkSheetOpen(page, "skill-picker");
  else {
    // The picker stays inside its panel. Not the page: at 768 px the builder's own header
    // actions are wider than the viewport, with or without skills.
    const overflow = await panel.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(overflow, "the panel scrolls sideways").toBeLessThanOrEqual(0);
    await screenshot(page, "skill-picker");
  }
});

test("published templates: the gallery card, the run sheet and the publish sheet", async ({
  page,
  request,
}) => {
  const { id, name } = await publishedTemplate(request, "layout");
  await page.goto("/templates");
  const card = page
    .getByRole("region", { name: "From your workspace" })
    .getByTestId("workspace-template-card")
    .filter({ hasText: name });
  await expect(card).toBeVisible();
  await checkPage(page, "published-template-gallery");
  await card.getByRole("button", { name: /Start/ }).click();
  await expect(page.getByTestId("workflow-run-sheet").getByLabel("Greeting")).toBeVisible();
  await checkSheetOpen(page, "workflow-run-sheet");
  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Publish as template" }).click();
  await expect(page.getByTestId("publish-template-sheet")).toBeVisible();
  await checkSheetOpen(page, "publish-template-sheet");
  await page
    .getByTestId("publish-template-sheet")
    .getByRole("button", { name: "Fill from a file" })
    .click();
  await checkSheetOpen(page, "publish-template-fill");
});

test("golden cases, the publishing gate and a case saved from a run", async ({ page, request }) => {
  test.slow();
  const { id, runId } = await gatedWorkflow(request, "layout");
  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Golden cases" }).click();
  await expect(page.getByTestId("case-writes-notes")).toBeVisible();
  await checkSheetOpen(page, "golden-cases-sheet");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Publish version 2" }).click();
  await expect(page.getByTestId("planned-runs")).toBeVisible();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "publish-gate");
  await page.goto(`/runs/${runId}`);
  await page.getByRole("button", { name: "Save as golden case" }).click();
  await expect(page.getByTestId("usual-figures")).toBeVisible();
  await checkSheetOpen(page, "save-case-sheet");
});

test("workflows", async ({ page, request }) => {
  await workflowFromTemplate(request, "generate-docs");
  await page.goto("/workflows");
  await expect(page.locator("[data-workflow-id]").filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "workflows");
  await page.goto("/workflows?blank=1");
  await expect(page.getByTestId("new-workflow-sheet").getByRole("radio").first()).toBeVisible();
  await checkSheetOpen(page, "new-workflow-sheet");
});

test("a draft of the Architect", async ({ page, request }) => {
  const draftId = await askDraft(request, {
    goal: "Document the repo and open a PR after my approval",
    base: { name: `E2E layout draft ${Date.now()}` },
  });
  await finishedDraft(request, draftId);
  await page.goto(`/workflows/drafts/${draftId}`);
  await expect(page.getByRole("list", { name: "Steps of the draft" })).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0); // the draft and its activity have loaded
  await checkPage(page, "workflow-draft");
});

test("the goal sheet", async ({ page }) => {
  await page.goto("/templates?describe=1");
  await expect(page.getByTestId("goal-sheet").getByLabel("Goal")).toBeVisible();
  await checkSheetOpen(page, "goal-sheet");
});

test("workflow builder", async ({ page, request }) => {
  const id = await workflowFromTemplate(request, "audit-codebase");
  await page.goto(`/workflows/${id}`);
  await expect(page.getByTestId("builder-node").first()).toBeVisible();
  // The canvas scrolls inside its box, never the page.
  await checkPage(page, "workflow-builder");
});

test("workflow builder with the Architect's chat open and a proposal previewed", async ({
  page,
  request,
}) => {
  const id = await workflowWithProposal(request);
  await page.goto(`/workflows/${id}?architect=1`);
  await expect(page.getByTestId("proposal-block").filter({ visible: true })).toBeVisible();
  await expect(page.getByTestId("diff-badge").first()).toBeVisible();
  // From 1024 px the chat is the right-hand pane; below it a sheet that fits the viewport.
  await expectNoHorizontalScroll(page);
  await screenshot(page, "workflow-builder-architect");
});

/** The sheet is a dialog over the page: it must fit the viewport too, and scroll inside. */
async function checkSheet(page: Page, name: string) {
  const sheet = page.getByTestId("new-run-sheet");
  await expect(sheet).toBeVisible();
  // Measure it where it rests, not while it slides in.
  await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
  await expectNoHorizontalScroll(page);
  const box = (await sheet.boundingBox())!;
  const viewport = page.viewportSize()!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);
  await expect(sheet.getByRole("button", { name: "Start run" })).toBeInViewport();
  await screenshot(page, name);
}

test("the New run sheet, ready to start", async ({ page }) => {
  await page.goto("/templates?template=generate-docs");
  const sheet = page.getByTestId("new-run-sheet");
  await sheet.getByRole("combobox", { name: "Repository" }).click();
  await page.getByRole("option", { name: new RegExp(DOCS_DEMO) }).click();
  await sheet.getByLabel("Extra instructions (optional)").fill("Keep each page short.");
  await checkSheet(page, "new-run-sheet");
});

test("the New run sheet, before connecting", async ({ page }) => {
  await pretendConnections(page, "none");
  await page.goto("/templates?template=generate-docs");
  await expect(page.getByRole("button", { name: "Connect GitHub" })).toBeVisible();
  await checkSheet(page, "new-run-sheet-checklist");
});

/** The secondary nav sits beside the sub-page from 768 px and above it below that (11.7). */
async function expectSettingsLayout(page: Page) {
  const nav = (await page.getByRole("navigation", { name: "Settings" }).boundingBox())!;
  const content = (await page.getByRole("heading", { level: 2 }).first().boundingBox())!;
  if (page.viewportSize()!.width >= 768) expect(nav.x + nav.width).toBeLessThan(content.x);
  else expect(nav.y + nav.height).toBeLessThanOrEqual(content.y);
}

test("settings opens Integrations, keeping its query", async ({ page }) => {
  await page.goto("/settings?github=error&reason=denied");
  await expect(page).toHaveURL(/\/settings\/integrations\?github=error&reason=denied$/);
});

test("settings: integrations", async ({ page }) => {
  await page.goto("/settings/integrations");
  await expect(page.getByTestId("claude-status")).toBeVisible();
  await expect(page.getByTestId("github-status")).toBeVisible();
  await expectSettingsLayout(page);
  await checkPage(page, "settings-integrations");
});

test("settings: models and pricing", async ({ page }) => {
  await page.goto("/settings/models");
  const table = page.getByRole("table", { name: /Model prices/ });
  const list = page.getByRole("list", { name: /Model prices/ });
  // The card shows a table from 720 px of its own width, a list below that (a container
  // query): one of them, never both.
  await expect(table.or(list).filter({ visible: true })).toHaveCount(1);
  if (page.viewportSize()!.width >= 1440) await expect(table).toBeVisible();
  if (await table.isVisible()) {
    // Done when (11.7): the pricing table fits its card, with no scroll of its own.
    const overflow = await table.evaluate(
      (t) => t.parentElement!.scrollWidth - t.parentElement!.clientWidth,
    );
    expect(overflow, "pricing table scrolls sideways").toBeLessThanOrEqual(0);
  }
  await expectSettingsLayout(page);
  await checkPage(page, "settings-models");
});

test("settings: limits and budgets, with unsaved changes", async ({ page }) => {
  await page.goto("/settings/limits");
  await expect(page.getByTestId("limits-save-bar")).toBeHidden();
  await page.getByLabel("Loop iterations").fill("2");
  await expect(page.getByTestId("limits-save-bar")).toBeVisible();
  await expectSettingsLayout(page);
  await checkPage(page, "settings-limits");
});

test("settings: triggers", async ({ page, request }) => {
  await ensureJiraTrigger(request);
  await page.goto("/settings/triggers");
  const table = page.getByRole("table", { name: "Jira triggers" });
  const list = page.getByRole("list", { name: "Jira triggers" });
  // A table from 720 px of the card's own width, a list below that: one of them, never both.
  await expect(table.or(list).filter({ visible: true })).toHaveCount(1);
  if (page.viewportSize()!.width >= 1440) await expect(table).toBeVisible();
  await expect(page.getByTestId("jira-listening")).toBeVisible();
  await expectSettingsLayout(page);
  await checkPage(page, "settings-triggers");
});

test("settings: the Jira fields sheet", async ({ page, request }) => {
  await ensureJiraTrigger(request);
  await page.goto("/settings/integrations");
  await page.getByRole("button", { name: "Map fields of Acme" }).click();
  const sheet = page.getByTestId("jira-fields-sheet");
  await expect(sheet.getByLabel("Story points")).toBeEnabled();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "settings-jira-fields");
});

test("audit log", async ({ page, request }) => {
  await startRun(request, [WRITER], "E2E audit layout");
  await page.goto("/audit");
  await expect(page.locator("[data-action]").filter({ visible: true }).first()).toBeVisible();
  await checkPage(page, "audit");
});

test("settings, not connected", async ({ page }) => {
  await pretendConnections(page, "none");
  await page.goto("/settings/integrations");
  await expect(page.getByLabel("Claude API key")).toBeVisible();
  await expect(page.getByRole("button", { name: "Install GitHub App" })).toBeVisible();
  await checkPage(page, "settings-not-connected");
});

test("settings, GitHub needs attention", async ({ page }) => {
  await pretendConnections(page, "github-gone");
  await page.goto("/settings/integrations");
  await expect(page.getByRole("button", { name: "Reconnect" })).toBeVisible();
  await checkPage(page, "settings-needs-attention");
});

test("a finished run", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER]);
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-status").filter({ visible: true })).toHaveAttribute(
    "data-status",
    "succeeded",
    {
      timeout: 30_000,
    },
  );
  await expect(page.getByRole("button", { name: "Rerun", exact: true })).toBeVisible();
  await checkPage(page, "run-finished");
});

test("an agent's activity, its work open", async ({ page, request }) => {
  const runId = await startRun(request, [REPO_READER], "E2E work layout", DOCS_DEMO_URL);
  await page.goto(`/runs/${runId}?step=reader&tab=activity`);
  await expect(page.getByTestId("run-status").filter({ visible: true })).toHaveAttribute(
    "data-status",
    "succeeded",
    { timeout: 60_000 },
  );
  await page.getByTestId("work-block").getByRole("button").first().click();
  await expect(page.getByTestId("tool-intent").first()).toBeVisible();
  // On a phone the linked step opens in its sheet over the console.
  if (page.viewportSize()!.width < 768) await checkSheetOpen(page, "run-activity");
  else await checkPage(page, "run-activity");
});

test("a failed run", async ({ page, request }) => {
  const runId = await startRun(request, [FAILING]);
  await page.goto(`/runs/${runId}`);
  const banner = page.getByTestId("run-banner");
  await expect(banner).toHaveAttribute("data-kind", "failed", { timeout: 30_000 });
  // Done when (11.6): the failing step and its reason are seen without scrolling.
  await expect(banner).toContainText("Failed at broken");
  await expect(banner).toBeInViewport({ ratio: 1 });
  await checkPage(page, "run-failed");
});

test("a run failed at a typed port", async ({ page, request }) => {
  const runId = await startRun(request, [TYPED_READER], "E2E typed port layout");
  await page.goto(`/runs/${runId}`);
  const banner = page.getByTestId("run-banner");
  await expect(banner).toHaveAttribute("data-kind", "failed", { timeout: 30_000 });
  await checkPage(page, "run-port-failed");
  // A link to the failing step shows its port errors, in the step sheet on a phone.
  await page.goto(`/runs/${runId}?step=writer`);
  await expect(page.getByTestId("step-panel").getByTestId("port-errors")).toBeVisible();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "run-port-failed-step");
});

test("a run's artifacts, and one open in its sheet", async ({ page, request }) => {
  const runId = await startRun(
    request,
    [{ ...TYPED_WRITER, writes: "findings.json" }],
    "E2E artifacts layout",
    undefined,
    '{"findings": [{"id": "F1"}]}',
  );
  await page.goto(`/runs/${runId}?view=artifacts`);
  await expect(page.getByTestId("run-artifact")).toBeVisible({ timeout: 30_000 });
  await checkPage(page, "run-artifacts");
  await page
    .getByTestId("run-artifact")
    .getByRole("button", { name: /findings\.json/ })
    .click();
  await expect(page.getByTestId("artifact-sheet").getByRole("group").first()).toBeVisible();
  await screenshot(page, "run-artifact-sheet");
});

test("a scan step's findings", async ({ page, request }) => {
  const runId = await startRun(request, SCANS, "E2E scan layout", DOCS_DEMO_URL);
  await page.goto(`/runs/${runId}?step=lint`);
  await expect(page.getByTestId("step-panel").getByTestId("findings-view")).toBeVisible({
    timeout: 60_000,
  });
  // On a phone a link to a step opens it in a sheet over the page.
  if (test.info().project.name === "mobile-375") await checkSheetOpen(page, "run-scan-findings");
  else await checkPage(page, "run-scan-findings");
});

test("runs, with a run's menu open", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER]);
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-status").filter({ visible: true })).toHaveAttribute(
    "data-status",
    "succeeded",
    {
      timeout: 30_000,
    },
  );
  await page.goto("/runs");
  const row = page.locator(`[data-run-id="${runId}"]`).filter({ visible: true });
  await row.getByRole("button", { name: /^Actions for/ }).click();
  await expect(page.getByRole("menuitem", { name: "Rerun" })).toBeVisible();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "runs-row-menu");
});

test("a run paused by a circuit breaker", async ({ page, request }) => {
  const runId = await startRun(request, [REPEATER], "E2E paused layout", DOCS_DEMO_URL);
  await page.goto(`/runs/${runId}`);
  const dock = page.getByTestId("approval-dock").filter({ visible: true });
  await expect(dock).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("run-banner")).toHaveAttribute("data-kind", "paused");
  await checkPage(page, "run-paused");

  // As at a gate, the whole dock is in the viewport with its buttons, and fits its width.
  const viewport = page.viewportSize()!;
  const box = (await dock.boundingBox())!;
  expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + 1);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);
  for (const name of [/Resume/, /Cancel run/, "Review details"]) {
    await expect(dock.getByRole("button", { name })).toBeInViewport({ ratio: 1 });
  }
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("inbox, with a paused run under review", async ({ page, request }) => {
  const runId = await startRun(request, [REPEATER], "E2E paused inbox layout", DOCS_DEMO_URL);
  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  await expect(review.getByTestId("breaker-details")).toBeVisible({ timeout: 60_000 });
  await checkPage(page, "inbox-paused");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("a run waiting at a gate", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER, GATE]);
  await page.goto(`/runs/${runId}`);
  const dock = page.getByTestId("approval-dock").filter({ visible: true });
  await expect(dock).toBeVisible({ timeout: 30_000 });
  await checkPage(page, "run-waiting");

  // The gate is visible without scrolling (roadmap 2.6): the whole dock is in the viewport,
  // its buttons included, and fits its width.
  const viewport = page.viewportSize()!;
  const box = (await dock.boundingBox())!;
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + 1);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);
  for (const name of [/Approve/, /Reject/, "Review details"]) {
    await expect(dock.getByRole("button", { name })).toBeInViewport({ ratio: 1 });
  }

  // Scrolled to the end, the selected step is above the dock, not under it: on a phone, where
  // a step opens in a sheet, the last row of the step list.
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const last =
    test.info().project.name === "mobile-375"
      ? page.getByTestId("step-row").filter({ visible: true }).last()
      : page.getByTestId("step-panel");
  const lastBox = (await last.boundingBox())!;
  const dockTop = (await dock.boundingBox())!.y;
  expect(lastBox.y + lastBox.height).toBeLessThanOrEqual(dockTop + 1);
  await screenshot(page, "run-waiting-end");
});

test("a run's graph, waiting at a gate", async ({ page, request }) => {
  const runId = await startRun(request, [MAP, COMBINE, GATE]);
  await page.goto(`/runs/${runId}?view=graph`);
  const dock = page.getByTestId("approval-dock").filter({ visible: true });
  await expect(dock).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("map-node")).toHaveCount(4);
  await checkPage(page, "run-graph");

  // The map scrolls in its own box, which ends above the dock once the page is scrolled down.
  const graph = page.getByTestId("run-map");
  const box = (await graph.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width + 1);
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const scrolled = (await graph.boundingBox())!;
  expect(scrolled.y + scrolled.height).toBeLessThanOrEqual((await dock.boundingBox())!.y + 1);

  await page.locator('[data-testid="map-node"][data-node="worker"]').click();
  await expect(page.getByTestId("step-panel")).toHaveAttribute("data-key", "each[1]/worker");
  await expectNoHorizontalScroll(page);
  await screenshot(page, "run-graph-step");

  // An event's payload opens in a drawer that fits the viewport.
  await page.getByRole("tab", { name: "Events" }).click();
  await page.getByTestId("event-row").first().getByRole("button").click();
  await expect(page.getByTestId("event-drawer")).toBeVisible();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "run-event-drawer");
});

test("the gate review sheet", async ({ page, request }) => {
  test.setTimeout(120_000);
  const runId = await startReviewRun(request, "E2E review layout");
  await page.goto(`/runs/${runId}`);
  const dock = page.getByTestId("approval-dock").filter({ visible: true });
  await expect(dock).toBeVisible({ timeout: 60_000 });
  await dock.getByRole("button", { name: "Review details" }).click();
  const review = page.getByTestId("gate-review");
  const diff = review.locator(".monaco-diff-editor");
  await expect(diff).toBeVisible({ timeout: 30_000 });

  // From 1024 px the files are listed beside a side-by-side diff; below, a picker sits above an
  // inline one. Either way the diff fits the viewport and scrolls in its own box.
  const viewport = page.viewportSize()!;
  if (viewport.width >= 1024) {
    await expect(review.getByRole("navigation", { name: "Changed files" })).toBeVisible();
    await expect(review.locator(".editor.original")).toBeVisible();
  } else {
    await expect(review.getByLabel(/File 1 of/)).toBeVisible();
  }
  const box = (await diff.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);
  await expect(review.getByRole("button", { name: /^Approve/ })).toBeInViewport({ ratio: 1 });
  await expectNoHorizontalScroll(page);
  await screenshot(page, "run-review");
  await page.keyboard.press("Escape");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("the console with the Edited tile, and the workflow history with the share", async ({
  page,
  request,
}) => {
  const workflowId = await workflowFromTemplate(request, "generate-docs");
  const runId = await startRun(request, [WRITER], "E2E edit share");
  await mockEditShare(page, runId, workflowId);
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-edited")).toBeVisible({ timeout: 30_000 });
  await expectNoHorizontalScroll(page);
  await screenshot(page, "run-edited");
  await page.goto(`/workflows/${workflowId}?history=1`);
  await expect(page.getByTestId("share-weeks")).toBeVisible({ timeout: 30_000 });
  await expectNoHorizontalScroll(page);
  await screenshot(page, "workflow-history-share");
});

test("the review sheet with the turn behind a hunk open", async ({ page }) => {
  await mockWhyGate(page);
  await page.goto(`/inbox?run=${WHY_RUN}`);
  await page
    .getByTestId("inbox-review")
    .filter({ visible: true })
    .getByRole("button", { name: /^Review \d+ file/ })
    .click();
  const review = page.getByTestId("gate-review");
  await expect(review.locator("[data-why-zone]")).toHaveCount(2, { timeout: 30_000 });
  const wide = page.viewportSize()!.width >= 1024;
  if (!wide) await review.getByRole("button", { name: /^Why/ }).click();
  await review.getByTestId("why-row").last().getByRole("button", { name: "Open turn" }).click();
  await expect(review.getByTestId("turn-body")).toBeVisible();
  // From 1024 px the turn sits beside the diff; below it replaces the diff.
  if (wide) await expect(review.getByTestId("diff")).toBeVisible();
  else await expect(review.getByTestId("diff")).toBeHidden();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "review-why");
});

test("the repository profile sheet", async ({ page, request }) => {
  test.setTimeout(120_000);
  const runId = await startRun(request, [REPO_READER], "E2E profile layout", DOCS_DEMO_URL);
  await page.goto(`/runs/${runId}`);
  await page.getByRole("button", { name: "Show the repository profile" }).click();
  const sheet = page.getByRole("dialog", { name: "Repository profile" });
  await expect(sheet.getByRole("heading", { name: "Modules" })).toBeVisible({ timeout: 60_000 });
  // Wide content scrolls in the sheet, never in the page; modules are a table from 768 px and
  // cards below.
  const viewport = page.viewportSize()!;
  if (viewport.width >= 768) await expect(sheet.getByRole("table")).toBeVisible();
  else await expect(sheet.getByRole("table")).toBeHidden();
  await expectNoHorizontalScroll(page);
  await screenshot(page, "run-repo-profile");
  await page.keyboard.press("Escape");
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("an unknown run", async ({ page }) => {
  await page.goto("/runs/00000000-0000-0000-0000-000000000000");
  await expect(page.getByText("Run not found.")).toBeVisible();
  await checkPage(page, "run-not-found");
});

test("the MCP explorer: overview, tools, resources, history and notifications", async ({
  page,
  request,
}) => {
  const connectionId = await ensureShownMcp(request);
  await mockExplorer(page);
  await page.goto(`/tools/connections/${connectionId}`);
  await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
  await checkPage(page, "explorer-overview");
  for (const [name, screenshotName, ready] of [
    [/^Tools/, "explorer-tools", "lookup_owner"],
    [/^Resources/, "explorer-resources", "handbook"],
    [/^History/, "explorer-history", "tools/list"],
    [/^Notifications/, "explorer-notifications", "notifications/message"],
  ] as const) {
    await page.getByRole("tab", { name }).click();
    await expect(page.getByText(ready).filter({ visible: true }).first()).toBeVisible();
    await checkPage(page, screenshotName);
  }
  await page.getByRole("tab", { name: /^History/ }).click();
  await page
    .getByRole("button", { name: /^tools\/list/ })
    .filter({ visible: true })
    .click();
  await expect(page.getByText("Response").filter({ visible: true })).toBeVisible();
  await checkPage(page, "explorer-history-entry");
  // A nested form, and an answer in both views (schema-forms.md).
  await page.getByRole("tab", { name: /^Tools/ }).click();
  await page
    .getByRole("button", { name: /^review_plan/ })
    .filter({ visible: true })
    .click();
  await expect(page.getByLabel("Path").filter({ visible: true })).toBeVisible();
  await checkPage(page, "explorer-nested-form");
  await page.getByLabel("Path").filter({ visible: true }).fill("docs/a.md");
  await page.getByRole("button", { name: "Run", exact: true }).filter({ visible: true }).click();
  await expect(page.getByTestId("test-result").filter({ visible: true })).toBeVisible();
  await checkPage(page, "explorer-result-rendered");
  await page.getByRole("tab", { name: "JSON" }).filter({ visible: true }).click();
  await checkPage(page, "explorer-result-json");
});

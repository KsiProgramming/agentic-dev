import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { askDraft, finishedDraft } from "./architect";
import { workflowWithProposal } from "./chat";
import { DOCS_DEMO, ensureJiraTrigger, pretendConnections } from "./connections";
import {
  apiURL,
  COMBINE,
  DOCS_DEMO_URL,
  FAILING,
  evidencePack,
  judgedEvidencePack,
  GATE,
  MAP,
  REPEATER,
  REPO_READER,
  REPO_WRITER,
  SCANS,
  startReviewRun,
  startRun,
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
import { gatedWorkflow } from "./gate";
import { createWorkflow, publishedTemplate, workflowFromTemplate } from "./workflows";
import { mockEditShare } from "./edit-share-mock";
import { emptyEvals, failingEvals, THIRTY_ID, thirtyVersions } from "./evals-mock";
import { mockWhyGate, WHY_RUN } from "./why-mock";

/** WCAG 2.2 AA, as the mission's UI quality target asks. */
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

/** Fails on serious or critical axe violations, listing each rule and the elements it hit. */
async function expectNoSeriousIssues(page: Page) {
  // A dialog or sheet that is still fading in is semi-transparent, and axe reads its colours
  // mid-way (a contrast hit that comes and goes). Spinners never end, so only finite animations.
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((a) => a.effect?.getComputedTiming().iterations !== Infinity)
        .map((a) => a.finished.catch(() => undefined)),
    ),
  );
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const serious = violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
  expect(serious).toEqual([]);
}

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`${colorScheme} theme`, () => {
    test.use({ colorScheme });

    /** Opens `path` and checks the theme follows the system setting before axe runs. */
    async function open(page: Page, path: string) {
      await page.goto(path);
      const html = page.locator("html");
      if (colorScheme === "dark") await expect(html).toHaveClass(/\bdark\b/);
      else await expect(html).not.toHaveClass(/\bdark\b/);
    }

    test("runs has no serious a11y issues", async ({ page }) => {
      await open(page, "/runs");
      await expect(page.getByRole("navigation", { name: "Views" })).toBeVisible();
      await expect(page.getByRole("status")).toHaveCount(0); // the list has loaded
      await expect(page.getByTestId("workspace-name")).toBeAttached();
      await expectNoSeriousIssues(page);
    });

    test("templates has no serious a11y issues", async ({ page }) => {
      await open(page, "/templates");
      await expect(page.getByTestId("template-card").first()).toBeVisible();
      await expect(page.getByRole("status")).toHaveCount(0); // the gallery has loaded
      await expectNoSeriousIssues(page);
    });

    test("tools: the list, the connections, the definition sheet and a tool have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const toolId = await ensureShownTool(request);
      await open(page, "/tools");
      await expect(
        page.getByText(`custom.${toolId}`).filter({ visible: true }).first(),
      ).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, "/tools?tab=connections");
      await expect(page.getByText("e2e-shown").filter({ visible: true }).first()).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, "/tools?explore=1");
      const adding = page.getByRole("dialog", { name: "Add connection" });
      await expect(adding.getByLabel("Kind")).toHaveValue("mcp");
      await adding.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await open(page, "/tools?new=1");
      const sheet = page.getByRole("dialog");
      await expect(sheet.getByLabel("Tool id")).toBeVisible();
      await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await open(page, `/tools/${toolId}`);
      await expect(page.getByRole("heading", { level: 1 })).toContainText(`custom.${toolId}`);
      await expectNoSeriousIssues(page);
    });

    test("skills: the list, the import sheet, a skill's tabs, its edit sheet and the picker have no serious a11y issues", async ({
      page,
      request,
    }) => {
      test.slow(); // seven screens
      const skill = await ensureShownSkill(request);
      await open(page, "/skills");
      await expect(page.getByText(skill).filter({ visible: true }).first()).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, "/skills?import=1");
      await expect(page.getByTestId("import-sheet").getByText("Choose a folder")).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, `/skills/${skill}`);
      await expect(page.getByText("Module brief").first()).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("button", { name: "Edit as new version" }).click();
      const edit = page.getByTestId("edit-sheet");
      await expect(edit.getByRole("textbox", { name: "Instructions" })).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, `/skills/${skill}?tab=used-by`);
      await expect(page.getByRole("status")).toHaveCount(0);
      await expectNoSeriousIssues(page);
      const workflowId = `e2e-a11y-skills-${colorScheme}-${Date.now()}`;
      await createWorkflow(request, {
        spec_version: "0",
        id: workflowId,
        name: "E2E a11y skills",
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
      await open(page, `/workflows/${workflowId}`);
      await page.getByRole("button", { name: "Edit parameters of writer" }).click();
      const panel = page.getByTestId("node-panel").filter({ visible: true });
      await expect(panel.getByRole("button", { name: "Grant 1 tool" })).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("team prompts and MCP grants: the screens have no serious a11y issues", async ({
      page,
      request,
    }) => {
      test.slow();
      const { prompt, connection } = await ensureShownPrompt(request);
      await mockCapture(page, connection);
      await open(page, "/tools?tab=prompts");
      await expect(page.getByText(prompt).filter({ visible: true }).first()).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, `/tools/prompts/${prompt}`);
      await expect(page.getByRole("region", { name: "Instructions" })).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("button", { name: "Capture again" }).first().click();
      const sheet = page.getByTestId("capture-sheet");
      await expect(sheet.getByRole("textbox", { name: "Instructions" })).toBeVisible();
      await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await open(page, `/workflows/${await shownWorkflow(request, `a11y-${colorScheme}`)}`);
      await page.getByRole("button", { name: "Edit parameters of writer" }).click();
      const panel = page.getByTestId("node-panel").filter({ visible: true });
      await expect(panel.getByRole("region", { name: "Preview" })).toBeVisible();
      await panel.getByRole("button", { name: "Add resource" }).click();
      await expect(panel.getByLabel("Connection")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the MCP explorer: its tabs have no serious a11y issues", async ({ page, request }) => {
      const connectionId = await ensureShownMcp(request);
      await mockExplorer(page);
      await open(page, `/tools/connections/${connectionId}`);
      await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
      await expectNoSeriousIssues(page);
      for (const [name, ready] of [
        [/^Tools/, "lookup_owner"],
        [/^Resources/, "handbook"],
        [/^Prompts/, "This server offers no prompts."],
        [/^History/, "tools/list"],
        [/^Notifications/, "notifications/message"],
      ] as const) {
        await page.getByRole("tab", { name }).click();
        await expect(page.getByText(ready).filter({ visible: true }).first()).toBeVisible();
        await expectNoSeriousIssues(page);
      }
      // A nested form, and an answer in both views (schema-forms.md).
      await page.getByRole("tab", { name: /^Tools/ }).click();
      await page
        .getByRole("button", { name: /^review_plan/ })
        .filter({ visible: true })
        .click();
      await expect(page.getByLabel("Path").filter({ visible: true })).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByLabel("Path").filter({ visible: true }).fill("docs/a.md");
      await page
        .getByRole("button", { name: "Run", exact: true })
        .filter({ visible: true })
        .click();
      await expect(page.getByTestId("test-result").filter({ visible: true })).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("tab", { name: "JSON" }).filter({ visible: true }).click();
      await expectNoSeriousIssues(page);
    });

    test("drafts from a file: the sheet, the draft pages and their forms have no serious a11y issues", async ({
      page,
      request,
    }) => {
      test.slow(); // five screens, two drafts
      const tools = await readyDraft(request, "tool");
      const skill = await readyDraft(request, "skill");
      await open(page, "/tools?draft=1");
      const asking = page.getByTestId("definition-draft-sheet");
      await expect(asking.getByLabel("Markdown file: Markdown file")).toBeVisible();
      await asking.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await open(page, `/tools/drafts/${tools}`);
      await expect(page.getByTestId("drafted-tool")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("button", { name: /^Open in form/ }).click();
      const form = page.getByTestId("definition-sheet");
      await expect(form.getByRole("group", { name: "Does it write?" })).toBeVisible();
      await form.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await open(page, `/skills/drafts/${skill}`);
      await expect(page.getByTestId("drafted-skill")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("button", { name: "Open in form" }).click();
      const edit = page.getByTestId("edit-sheet");
      await expect(edit.getByRole("textbox", { name: "Instructions" })).toBeVisible();
      await edit.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
    });

    test("published templates: the gallery card, the run sheet and the publish sheet have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const { id, name } = await publishedTemplate(request, `a11y-${colorScheme}`);
      await open(page, "/templates");
      const card = page
        .getByRole("region", { name: "From your workspace" })
        .getByTestId("workspace-template-card")
        .filter({ hasText: name });
      await expect(card).toBeVisible();
      await expectNoSeriousIssues(page);
      await card.getByRole("button", { name: /Start/ }).click();
      const run = page.getByTestId("workflow-run-sheet");
      await expect(run.getByLabel("Greeting")).toBeVisible();
      await run.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await open(page, `/workflows/${id}`);
      await page.getByRole("button", { name: "Publish as template" }).click();
      const sheet = page.getByTestId("publish-template-sheet");
      await expect(sheet).toBeVisible();
      await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
      await sheet.getByRole("button", { name: "Fill from a file" }).click();
      await expect(sheet.getByLabel("Markdown file: Markdown file")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("golden cases, the publishing gate and a case saved from a run have no serious a11y issues", async ({
      page,
      request,
    }) => {
      test.slow();
      const { id, runId } = await gatedWorkflow(request, `a11y-${colorScheme}`);
      await open(page, `/workflows/${id}`);
      await page.getByRole("button", { name: "Golden cases" }).click();
      await expect(page.getByTestId("case-writes-notes")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: "Publish version 2" }).click();
      await expect(page.getByTestId("planned-runs")).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, `/runs/${runId}`);
      await page.getByRole("button", { name: "Save as golden case" }).click();
      await expect(page.getByTestId("usual-figures")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the evals list, a subject, thirty versions, empty and error have no serious a11y issues", async ({
      page,
    }) => {
      await open(page, "/evals");
      await expect(
        page.locator('[data-eval="template:generate-docs"]').filter({ visible: true }),
      ).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, "/evals/templates/audit-codebase");
      await expect(page.getByRole("img", { name: /^Score over/ })).toBeVisible();
      await expectNoSeriousIssues(page);
      await thirtyVersions(page);
      await open(page, `/evals/workflows/${THIRTY_ID}`);
      await page
        .getByRole("button", { name: "Version 30", exact: true })
        .filter({ visible: true })
        .click();
      await expect(page.locator("[data-case]").filter({ visible: true }).first()).toBeVisible();
      await expectNoSeriousIssues(page);
      await emptyEvals(page);
      await open(page, "/evals");
      await expect(page.getByText("No golden cases yet.")).toBeVisible();
      await expectNoSeriousIssues(page);
      await failingEvals(page);
      await open(page, "/evals/templates/generate-docs");
      await expect(page.getByText("The database is unavailable")).toBeVisible({ timeout: 20_000 });
      await expectNoSeriousIssues(page);
    });

    test("workflows and the new workflow sheet have no serious a11y issues", async ({
      page,
      request,
    }) => {
      await workflowFromTemplate(request, "generate-docs");
      await open(page, "/workflows");
      await expect(
        page.locator("[data-workflow-id]").filter({ visible: true }).first(),
      ).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, "/workflows?blank=1");
      const sheet = page.getByTestId("new-workflow-sheet");
      await expect(sheet.getByRole("radio").first()).toBeVisible();
      // Check it where it rests: mid-slide, its fading text reads as low contrast.
      await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
    });

    test("a draft of the Architect and the goal sheet have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const draftId = await askDraft(request, {
        goal: "Document the repo and open a PR after my approval",
        base: { name: `E2E a11y draft ${Date.now()}` },
      });
      await finishedDraft(request, draftId);
      await open(page, `/workflows/drafts/${draftId}`);
      await expect(page.getByRole("list", { name: "Steps of the draft" })).toBeVisible();
      await expect(page.getByRole("status")).toHaveCount(0); // the draft and its activity have loaded
      await expectNoSeriousIssues(page);
      await open(page, "/templates?describe=1");
      const sheet = page.getByTestId("goal-sheet");
      await expect(sheet.getByLabel("Goal")).toBeVisible();
      // Check it where it rests: mid-slide, its fading text reads as low contrast.
      await sheet.evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)));
      await expectNoSeriousIssues(page);
    });

    test("the changes sheet with its commits has no serious a11y issues", async ({
      page,
      request,
    }) => {
      test.setTimeout(150_000);
      const runId = await startRun(
        request,
        [REPO_WRITER, FAILING],
        "E2E commits a11y",
        DOCS_DEMO_URL,
      );
      await open(page, `/runs/${runId}`);
      await expect(page.getByTestId("run-banner")).toHaveAttribute("data-kind", "failed", {
        timeout: 60_000,
      });
      await page.getByTestId("run-sandbox").getByRole("button", { name: "View changes" }).click();
      const commits = page.getByTestId("commits-list");
      await expect(commits).toBeVisible({ timeout: 30_000 });
      await commits.getByText("Trailers").first().click();
      await expect(page.locator(".monaco-diff-editor")).toBeVisible({ timeout: 30_000 });
      await expect(page.getByRole("textbox", { name: /, after/ })).toBeAttached({
        timeout: 30_000,
      });
      await expectNoSeriousIssues(page);
    });

    test("the New run sheet has no serious a11y issues", async ({ page }) => {
      await open(page, "/templates?template=generate-docs");
      const sheet = page.getByTestId("new-run-sheet");
      await sheet.getByRole("combobox", { name: "Repository" }).click();
      await expect(page.getByRole("option", { name: new RegExp(DOCS_DEMO) })).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("option", { name: new RegExp(DOCS_DEMO) }).click();
      await sheet.getByLabel("Output dir (optional)").fill("not valid!");
      await sheet.getByRole("button", { name: "Start run" }).click();
      await expect(sheet.getByRole("alert")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the New run checklist has no serious a11y issues", async ({ page }) => {
      await pretendConnections(page, "none");
      await open(page, "/templates?template=generate-docs");
      await page.getByRole("button", { name: "Add key" }).click();
      await expect(page.getByLabel("Claude API key")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the workflow builder has no serious a11y issues", async ({ page, request }) => {
      const id = await workflowFromTemplate(request, "audit-codebase");
      await open(page, `/workflows/${id}`);
      await expect(page.getByTestId("builder-node").first()).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the builder with the Architect's chat open and a proposal previewed has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const id = await workflowWithProposal(request);
      await open(page, `/workflows/${id}?architect=1`);
      await expect(page.getByTestId("proposal-block").filter({ visible: true })).toBeVisible();
      await expect(page.getByTestId("diff-badge").first()).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the builder's extract and publish dialogs have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const id = await workflowFromTemplate(request, "audit-codebase");
      await open(page, `/workflows/${id}`);
      const first = page.getByTestId("builder-node").filter({ visible: true }).nth(1);
      await first.getByRole("button", { name: /^Edit step / }).click();
      await page.getByRole("menuitem", { name: "Extract to composite…" }).click();
      await expect(page.getByRole("dialog")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
      const publish = page.getByRole("button", { name: /^Publish version/ });
      if (await publish.isEnabled()) {
        await publish.click();
        await expect(page.getByRole("alertdialog")).toBeVisible();
        await expectNoSeriousIssues(page);
        await page.keyboard.press("Escape");
      }
    });

    test("audit log has no serious a11y issues", async ({ page, request }) => {
      await startRun(request, [WRITER], "E2E audit a11y");
      await open(page, "/audit");
      await expect(page.locator("[data-action]").filter({ visible: true }).first()).toBeVisible();
      await expect(page.getByRole("status")).toHaveCount(0); // the log has loaded
      await expectNoSeriousIssues(page);
    });

    test("settings has no serious a11y issues", async ({ page }) => {
      await open(page, "/settings/integrations");
      await expect(page.getByTestId("claude-status")).toBeVisible();
      await expect(page.getByTestId("github-status")).toBeVisible();
      await page.getByRole("button", { name: /repositories accessible/ }).click();
      await expectNoSeriousIssues(page);
      await page.getByTestId("github-card").getByRole("button", { name: "Disconnect" }).click();
      await expect(page.getByRole("alertdialog")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
    });

    test("settings' models and limits sub-pages have no serious a11y issues", async ({ page }) => {
      await open(page, "/settings/models");
      await expect(page.getByRole("button", { name: "Add model" })).toBeVisible();
      await expectNoSeriousIssues(page);
      await open(page, "/settings/limits");
      await page.getByLabel("Loop iterations").fill("2");
      await expect(page.getByTestId("limits-save-bar")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("settings' triggers sub-page has no serious a11y issues", async ({ page, request }) => {
      await ensureJiraTrigger(request);
      await open(page, "/settings/triggers");
      await expect(
        page.getByTestId("jira-trigger").filter({ visible: true }).first(),
      ).toBeVisible();
      await expect(page.getByTestId("jira-listening")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("button", { name: "New trigger" }).click();
      await expect(page.getByTestId("jira-trigger-sheet")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
    });

    test("the Jira fields sheet has no serious a11y issues", async ({ page, request }) => {
      await ensureJiraTrigger(request);
      await open(page, "/settings/integrations");
      await page.getByRole("button", { name: "Map fields of Acme" }).click();
      const sheet = page.getByTestId("jira-fields-sheet");
      await expect(sheet.getByLabel("Story points")).toBeEnabled();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
    });

    test("the command palette and the user menu have no serious a11y issues", async ({ page }) => {
      await open(page, "/runs");
      await page.keyboard.press("ControlOrMeta+k");
      const palette = page.getByRole("dialog", { name: "Command palette" });
      await expect(palette).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
      await expect(palette).toBeHidden();
      if (page.viewportSize()!.width >= 1024) {
        await page
          .getByRole("complementary", { name: "Sidebar" })
          .getByRole("button", { name: "Preferences" })
          .click();
        await expect(page.getByRole("menu")).toBeVisible();
        await expectNoSeriousIssues(page);
      }
    });

    test("settings, not connected or needing attention, has no serious a11y issues", async ({
      page,
    }) => {
      await pretendConnections(page, "none");
      await open(page, "/settings/integrations");
      await page.getByRole("button", { name: "Save key" }).click();
      // In the page's content: Next's route announcer is an (empty) alert too.
      await expect(page.getByRole("main").getByRole("alert")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.unrouteAll();
      await pretendConnections(page, "github-gone");
      await page.reload();
      await expect(page.getByRole("button", { name: "Reconnect" })).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("a finished run has no serious a11y issues", async ({ page, request }) => {
      const runId = await startRun(request, [WRITER]);
      await open(page, `/runs/${runId}`);
      await expect(page.getByTestId("run-status").filter({ visible: true })).toHaveAttribute(
        "data-status",
        "succeeded",
        {
          timeout: 30_000,
        },
      );
      await expectNoSeriousIssues(page);
    });

    test("a run's artifacts and the artifact sheet have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(
        request,
        [{ ...TYPED_WRITER, writes: "findings.json" }],
        "E2E artifacts a11y",
        undefined,
        '{"findings": []}',
      );
      await open(page, `/runs/${runId}?view=artifacts`);
      await expect(page.getByTestId("run-artifact")).toBeVisible({ timeout: 30_000 });
      await expectNoSeriousIssues(page);
      await page
        .getByTestId("run-artifact")
        .getByRole("button", { name: /findings\.json/ })
        .click();
      await expect(page.getByTestId("artifact-sheet").getByRole("group").first()).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("a scan step's findings have no serious a11y issues", async ({ page, request }) => {
      const runId = await startRun(request, SCANS, "E2E scan a11y", DOCS_DEMO_URL);
      await open(page, `/runs/${runId}?step=lint`);
      await expect(page.getByTestId("step-panel").getByTestId("findings-view")).toBeVisible({
        timeout: 60_000,
      });
      await expectNoSeriousIssues(page);
    });

    test("a run failed at a typed port has no serious a11y issues", async ({ page, request }) => {
      const runId = await startRun(request, [TYPED_READER], "E2E typed port a11y");
      await open(page, `/runs/${runId}?step=writer`);
      await expect(page.getByTestId("step-panel").getByTestId("port-errors")).toBeVisible({
        timeout: 30_000,
      });
      await expectNoSeriousIssues(page);
    });

    test("an agent's work block, closed and open, has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [REPO_READER], "E2E work a11y", DOCS_DEMO_URL);
      await open(page, `/runs/${runId}?step=reader&tab=activity`);
      await expect(page.getByTestId("run-status").filter({ visible: true })).toHaveAttribute(
        "data-status",
        "succeeded",
        { timeout: 60_000 },
      );
      const header = page.getByTestId("work-block").getByRole("button").first();
      await expect(header).toHaveAttribute("aria-expanded", "false");
      await expectNoSeriousIssues(page);
      await header.click();
      await expect(page.getByTestId("tool-intent").first()).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("a run waiting at a gate has no serious a11y issues", async ({ page, request }) => {
      const runId = await startRun(request, [WRITER, GATE]);
      await open(page, `/runs/${runId}`);
      const dock = page.getByTestId("approval-dock").filter({ visible: true });
      await expect(dock).toBeVisible({ timeout: 30_000 });
      await expectNoSeriousIssues(page);

      await dock.getByRole("button", { name: "Review details" }).click();
      await expect(page.getByTestId("gate-details")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");

      await dock.getByRole("button", { name: /Reject/ }).click();
      await expect(page.getByRole("dialog", { name: /Reject/ })).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
    });

    test("a run paused by a circuit breaker has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [REPEATER], "E2E paused a11y", DOCS_DEMO_URL);
      await open(page, `/runs/${runId}`);
      const dock = page.getByTestId("approval-dock").filter({ visible: true });
      await expect(dock).toBeVisible({ timeout: 60_000 });
      await expectNoSeriousIssues(page);

      await dock.getByRole("button", { name: "Review details" }).click();
      await expect(page.getByTestId("gate-details")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");

      await dock.getByRole("button", { name: /Cancel run/ }).click();
      await expect(page.getByRole("dialog", { name: "Cancel this run?" })).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("the inbox, with a paused run under review, has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [REPEATER], "E2E paused inbox a11y", DOCS_DEMO_URL);
      await open(page, `/inbox?run=${runId}`);
      const review = page.getByTestId("inbox-review").filter({ visible: true });
      await expect(review.getByTestId("breaker-details")).toBeVisible({ timeout: 60_000 });
      await expectNoSeriousIssues(page);
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("the inbox, with a gate under review, has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [WRITER, GATE], "E2E inbox a11y");
      await open(page, `/inbox?run=${runId}`);
      const review = page.getByTestId("inbox-review").filter({ visible: true });
      await expect(review.getByRole("heading", { name: GATE.title })).toBeVisible({
        timeout: 30_000,
      });
      await expectNoSeriousIssues(page);
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    for (const failing of [false, true]) {
      test(`the inbox, a gate with ${failing ? "a failing" : "a passing"} evidence pack, has no serious a11y issues`, async ({
        page,
        request,
      }) => {
        const runId = await startRun(request, [WRITER, GATE], "E2E evidence a11y");
        await withEvidence(page, evidencePack(failing));
        await open(page, `/inbox?run=${runId}`);
        const review = page.getByTestId("inbox-review").filter({ visible: true });
        await expect(review.getByTestId("evidence")).toBeVisible({ timeout: 30_000 });
        await expectNoSeriousIssues(page);
        await request.post(`${apiURL}/runs/${runId}/cancel`);
      });
    }

    test("the inbox, a gate that guards three writes, has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startReviewRun(request, "E2E plans a11y");
      await withPlans(page);
      await open(page, `/inbox?run=${runId}`);
      const review = page.getByTestId("inbox-review").filter({ visible: true });
      await expect(review.getByTestId("write-plan")).toHaveCount(3, { timeout: 30_000 });
      await expectNoSeriousIssues(page);
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("the inbox, a gate with the run record item, has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startReviewRun(request, "E2E record a11y");
      await withPlans(page, PLANS_WITH_RECORD);
      await open(page, `/inbox?run=${runId}`);
      const review = page.getByTestId("inbox-review").filter({ visible: true });
      await expect(review.getByTestId("plan-public-warning")).toBeVisible({ timeout: 30_000 });
      await expectNoSeriousIssues(page);
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("a run with a failed record push has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [WRITER], "E2E record failed a11y");
      await withRecordEvent(page, "run_record_failed", { code: "push_refused", message: "no" });
      await open(page, `/runs/${runId}`);
      await expect(page.getByTestId("run-banner")).toContainText("run record", {
        timeout: 60_000,
      });
      await expectNoSeriousIssues(page);
    });

    test("Settings › Integrations, with the run records card, has no serious a11y issues", async ({
      page,
    }) => {
      await open(page, "/settings/integrations");
      await expect(page.getByTestId("run-record-card").getByRole("switch")).toHaveCount(2, {
        timeout: 30_000,
      });
      await expectNoSeriousIssues(page);
    });

    test("the inbox, a gate with coverage and criteria, has no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [WRITER, GATE], "E2E criteria a11y");
      await withEvidence(page, judgedEvidencePack());
      await open(page, `/inbox?run=${runId}`);
      const review = page.getByTestId("inbox-review").filter({ visible: true });
      await expect(review.getByTestId("evidence")).toBeVisible({ timeout: 30_000 });
      await expect(review.getByRole("list", { name: "Acceptance criteria" })).toBeVisible();
      await expectNoSeriousIssues(page);
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("the gate review sheet has no serious a11y issues", async ({ page, request }) => {
      test.setTimeout(120_000);
      const runId = await startReviewRun(request, "E2E review a11y");
      await open(page, `/runs/${runId}`);
      const dock = page.getByTestId("approval-dock").filter({ visible: true });
      await expect(dock).toBeVisible({ timeout: 60_000 });

      await dock.getByRole("button", { name: "Review details" }).click();
      const review = page.getByTestId("gate-review");
      await expect(review.locator(".monaco-diff-editor")).toBeVisible({ timeout: 30_000 });
      // Scan once both editors are set up with their names, not while Monaco is still mounting.
      await expect(review.getByRole("textbox", { name: /, before$/ })).toBeAttached();
      await expect(review.getByRole("textbox", { name: /, after/ })).toBeAttached();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("the console with the Edited tile and the History sheet have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const workflowId = await workflowFromTemplate(request, "generate-docs");
      const runId = await startRun(request, [WRITER], "E2E edit share");
      await mockEditShare(page, runId, workflowId);
      await open(page, `/runs/${runId}`);
      await expect(page.getByTestId("run-edited")).toBeVisible({ timeout: 30_000 });
      await expectNoSeriousIssues(page);
      await open(page, `/workflows/${workflowId}?history=1`);
      await expect(page.getByTestId("share-weeks")).toBeVisible({ timeout: 30_000 });
      await expectNoSeriousIssues(page);
    });

    test("the review sheet with a turn open has no serious a11y issues", async ({ page }) => {
      await mockWhyGate(page);
      await open(page, `/inbox?run=${WHY_RUN}`);
      await page
        .getByTestId("inbox-review")
        .filter({ visible: true })
        .getByRole("button", { name: /^Review \d+ file/ })
        .click();
      const review = page.getByTestId("gate-review");
      await expect(review.locator("[data-why-zone]")).toHaveCount(2, { timeout: 30_000 });
      await expect(review.getByRole("textbox", { name: /, before$/ })).toBeAttached();
      await expect(review.getByRole("textbox", { name: /, after/ })).toBeAttached();
      if (page.viewportSize()!.width < 1024) {
        await review.getByRole("button", { name: /^Why/ }).click();
      }
      await review.getByTestId("why-row").last().getByRole("button", { name: "Open turn" }).click();
      await expect(review.getByTestId("turn-body")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.getByRole("button", { name: "Close the turn" }).click();
      await expect(review.getByTestId("why-row").first()).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the repository profile sheet has no serious a11y issues", async ({ page, request }) => {
      test.setTimeout(120_000);
      const runId = await startRun(request, [REPO_READER], "E2E profile a11y", DOCS_DEMO_URL);
      await open(page, `/runs/${runId}`);
      await page.getByRole("button", { name: "Show the repository profile" }).click();
      const sheet = page.getByRole("dialog", { name: "Repository profile" });
      await expect(sheet.getByRole("heading", { name: "Modules" })).toBeVisible({
        timeout: 60_000,
      });
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
      await request.post(`${apiURL}/runs/${runId}/cancel`);
    });

    test("a run's graph, a selected node and an event's payload have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [MAP, COMBINE, GATE]);
      await open(page, `/runs/${runId}?view=graph`);
      await expect(page.getByTestId("approval-dock").filter({ visible: true })).toBeVisible({
        timeout: 30_000,
      });
      await expect(page.getByTestId("map-node")).toHaveCount(4);
      await expectNoSeriousIssues(page);

      await page.locator('[data-testid="map-node"][data-node="worker"]').click();
      await expect(page.getByTestId("step-panel")).toHaveAttribute("data-key", "each[1]/worker");
      await expectNoSeriousIssues(page);

      await page.getByRole("tab", { name: "Events" }).click();
      await page.getByTestId("event-row").first().getByRole("button").click();
      await expect(page.getByTestId("event-drawer")).toBeVisible();
      await expectNoSeriousIssues(page);
      await page.keyboard.press("Escape");
    });

    test("a finished run's Rerun and the runs list menu have no serious a11y issues", async ({
      page,
      request,
    }) => {
      const runId = await startRun(request, [WRITER]);
      await open(page, `/runs/${runId}`);
      await expect(page.getByRole("button", { name: "Rerun", exact: true })).toBeVisible({
        timeout: 30_000,
      });
      await expectNoSeriousIssues(page);
      await open(page, "/runs");
      const row = page.locator(`[data-run-id="${runId}"]`).filter({ visible: true });
      await row.getByRole("button", { name: /^Actions for/ }).click();
      await expect(page.getByRole("menuitem", { name: "Rerun" })).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("an unknown run has no serious a11y issues", async ({ page }) => {
      await open(page, "/runs/00000000-0000-0000-0000-000000000000");
      await expect(page.getByText("Run not found.")).toBeVisible();
      await expectNoSeriousIssues(page);
    });

    test("the open drawer has no serious a11y issues", async ({ page }) => {
      test.skip(page.viewportSize()!.width >= 1024, "the drawer is only used below 1024 px");
      await open(page, "/runs");
      await page.getByRole("button", { name: "Open navigation" }).click();
      await expect(page.getByRole("dialog", { name: "Navigation" })).toBeVisible();
      await expectNoSeriousIssues(page);
    });
  });
}

test.describe("keyboard", () => {
  test("the first Tab reaches the skip link, which moves focus to the content", async ({
    page,
  }) => {
    await page.goto("/runs");
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to content" });
    await expect(skip).toBeFocused();
    await expect(skip).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(page.locator("main#content")).toBeFocused();
  });

  test("the drawer keeps focus inside and gives it back on Escape", async ({ page }) => {
    test.skip(page.viewportSize()!.width >= 1024, "the drawer is only used below 1024 px");
    await page.goto("/runs");
    const button = page.getByRole("button", { name: "Open navigation" });
    await button.focus();
    await page.keyboard.press("Enter");
    const drawer = page.getByRole("dialog", { name: "Navigation" });
    await expect(drawer).toBeVisible();

    for (let i = 0; i < 6; i++) {
      await page.keyboard.press("Tab");
      const inside = await drawer.evaluate((el) => el.contains(document.activeElement));
      expect(inside, `focus left the drawer after ${i + 1} Tab(s)`).toBe(true);
    }

    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    await expect(button).toBeFocused();
  });

  test("a gate is decided from the keyboard: R opens Reject, Escape closes it, A approves", async ({
    page,
    request,
  }) => {
    const runId = await startRun(request, [WRITER, GATE]);
    await page.goto(`/runs/${runId}`);
    const dock = page.getByTestId("approval-dock").filter({ visible: true });
    await expect(dock).toBeVisible({ timeout: 30_000 });
    await expect(page).toHaveTitle(/^● Needs approval · Run /);

    await page.keyboard.press("r");
    const dialog = page.getByRole("dialog", { name: /Reject/ });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel("Comment (optional)")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();

    await page.keyboard.press("a");
    await expect(dock).toBeHidden({ timeout: 30_000 });
    await expect(page.getByTestId("run-status").filter({ visible: true })).toHaveAttribute(
      "data-status",
      "succeeded",
      {
        timeout: 30_000,
      },
    );
    // Other runs may still wait, which prefixes "(N) ● Needs approval · "; this run no longer does.
    await expect(page).not.toHaveTitle(/^● Needs approval · Run /);
  });

  test("the theme is chosen in the user menu from the keyboard", async ({ page }) => {
    await page.goto("/runs");
    if (page.viewportSize()!.width < 1024) {
      await page.getByRole("button", { name: /^Open navigation/ }).click();
    }
    await page.getByRole("button", { name: "Preferences" }).filter({ visible: true }).focus();
    await page.keyboard.press("Enter");
    await page.getByRole("menuitemradio", { name: "Dark" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    await page.reload();
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  });
});

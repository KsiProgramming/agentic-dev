import { expect, test, type Page } from "@playwright/test";

import { askDraft, finishedDraft } from "./architect";
import { chatWorkflow, conversationOn } from "./chat";
import { apiURL, e2eWorkspaceId } from "./workspace";
import { getWorkflow } from "./workflows";

/** Roadmap 9.5 (AC-4, second half): the Architect's chat docked to the canvas, its proposal drawn
 * as a diff, accepted in whole or in part. The Architect here is the stack's fake agent: a message
 * ending in "?" is answered with no ops; any other gets a proposal of three changes (a reviewer
 * after the first step, new instructions for that step, and a report step after the reviewer). */

const pane = (page: Page) => page.getByRole("complementary", { name: "Architect and parameters" });

async function say(page: Page, message: string) {
  const box = pane(page).getByLabel("Message to the Architect");
  await box.fill(message);
  await box.press("Enter");
}

test("a goal draft becomes a workflow on the canvas with its conversation open", async ({
  page,
  request,
}) => {
  const name = `E2E chat ${Date.now()}`;
  const id = name.toLowerCase().replaceAll(" ", "-");
  const draftId = await askDraft(request, {
    goal: "Document the repo and open a PR after my approval",
    base: { name },
  });
  expect((await finishedDraft(request, draftId)).status).toBe("valid");

  await page.goto(`/workflows/drafts/${draftId}`);
  await page.getByRole("button", { name: "Create workflow" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Create workflow" }).click();

  await expect(page).toHaveURL(new RegExp(`/workflows/${id}\\?architect=1$`));
  const turns = pane(page).getByTestId("architect-turn");
  await expect(turns).toHaveCount(1);
  await expect(turns.first()).toContainText("Document the repo and open a PR");
  await expect(turns.first()).toContainText("Accepted as version 2");
});

test("a question is answered with no proposal; a request is drawn as a diff and taken in part", async ({
  page,
  request,
}) => {
  const id = await chatWorkflow(request);
  await conversationOn(request, id);
  await page.goto(`/workflows/${id}?architect=1`);
  await expect(pane(page).getByTestId("architect-turn")).toHaveCount(1);

  // A question: answered, and nothing to accept.
  await say(page, "why two steps?");
  await expect(pane(page).getByTestId("architect-turn")).toHaveCount(2);
  await expect(pane(page).getByText("Answered")).toBeVisible({ timeout: 60_000 });
  await expect(pane(page).getByTestId("proposal-block")).toHaveCount(0);

  // A request: three changes, drawn on the canvas as a preview.
  await say(page, "add a reviewer before the PR");
  const block = pane(page).getByTestId("proposal-block");
  await expect(block).toBeVisible({ timeout: 60_000 });
  await expect(block.getByRole("checkbox")).toHaveCount(3);
  const canvas = page.getByTestId("builder-canvas");
  await expect(canvas.locator('[data-node="reviewer"]')).toBeVisible();
  await expect(canvas.locator('[data-node="report"]')).toBeVisible();
  await expect(canvas.locator('[data-node="reviewer"]').getByTestId("diff-badge")).toHaveText(
    "Added",
  );
  await expect(page.getByText("Accept or reject the Architect's proposal first.")).toBeVisible();

  // Ticking the dependent change ticks the reviewer it needs.
  await block.getByRole("checkbox", { name: /Add reviewer/ }).click();
  await expect(block.getByRole("checkbox", { name: /Add report/ })).not.toBeChecked();
  await block.getByRole("checkbox", { name: /Add report/ }).click();
  await expect(block.getByRole("checkbox", { name: /Add reviewer/ })).toBeChecked();

  // Accept two of the three: one unsaved edit, which Undo removes.
  await block.getByRole("checkbox", { name: /Change plan/ }).click();
  await block.getByRole("button", { name: "Accept selected (2)" }).click();
  await expect(page.getByTestId("builder-status")).toContainText("1 unsaved change");
  await expect(canvas.locator('[data-node="reviewer"]')).toBeVisible();
  await expect(canvas.getByTestId("diff-badge")).toHaveCount(0);
  await page.getByRole("button", { name: /^Undo: Architect:/ }).click();
  await expect(canvas.locator('[data-node="reviewer"]')).toHaveCount(0);
  await expect(page.getByTestId("builder-status")).not.toContainText("unsaved");
  await expect(block.getByText("Accepted 2 of 3 changes")).toBeVisible();
});

test("an accepted turn is saved as a version that names it, and a rejected one leaves nothing", async ({
  page,
  request,
}) => {
  const id = await chatWorkflow(request);
  await conversationOn(request, id);
  await page.goto(`/workflows/${id}?architect=1`);

  await say(page, "add a reviewer before the PR");
  const accept = pane(page).getByRole("button", { name: "Accept all" });
  await expect(accept).toBeVisible({ timeout: 60_000 });
  await accept.click();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByTestId("builder-status")).toContainText("Version 2");
  const saved = await getWorkflow(request, id);
  expect(saved.version).toBe(2);
  expect(saved.spec.root.steps.map((s) => s.id)).toEqual(["plan", "reviewer", "report", "ship"]);

  const audit = await request.get(`${apiURL}/workspaces/${e2eWorkspaceId()}/audit`, {
    params: { action: "workflow.updated" },
  });
  const entries = ((await audit.json()) as { items: { details: Record<string, unknown> }[] }).items;
  expect(entries.some((e) => Array.isArray(e.details.architect_turns))).toBe(true);

  // A second proposal is rejected: the canvas keeps what it had and nothing is unsaved.
  await say(page, "add a reviewer once more");
  const reject = pane(page).getByRole("button", { name: "Reject" });
  await expect(reject).toBeVisible({ timeout: 60_000 });
  await reject.click();
  await expect(pane(page).getByText("Rejected").first()).toBeVisible();
  await expect(page.getByTestId("builder-status")).not.toContainText("unsaved");
  expect((await getWorkflow(request, id)).version).toBe(2);
});

test("an unsaved canvas edit made before a message is part of the turn's base", async ({
  page,
  request,
}) => {
  const id = await chatWorkflow(request);
  await conversationOn(request, id);
  await page.goto(`/workflows/${id}?architect=1`);
  await page.getByRole("button", { name: "Edit step ship" }).click();
  await page.getByRole("menuitem", { name: "Move up" }).click();
  await expect(page.getByTestId("builder-status")).toContainText("1 unsaved change");

  await say(page, "why this order?");
  await expect(pane(page).getByText("Answered")).toBeVisible({ timeout: 60_000 });

  const listed = await request.get(`${apiURL}/architect/drafts`, {
    params: { workspace_id: e2eWorkspaceId() },
  });
  const turns = ((await listed.json()) as { items: { id: string; goal: string }[] }).items;
  const turn = turns.find((t) => t.goal === "why this order?")!;
  const detail = await request.get(`${apiURL}/architect/drafts/${turn.id}`, {
    params: { workspace_id: e2eWorkspaceId() },
  });
  const body = (await detail.json()) as { pending_ops: { op: string }[] | null };
  expect(body.pending_ops?.map((o) => o.op)).toEqual(["connect"]);
});

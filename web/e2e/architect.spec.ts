import { expect, test } from "@playwright/test";

import { askDraft, finishedDraft } from "./architect";
import { DOCS_DEMO } from "./connections";
import { apiURL, e2eWorkspaceId } from "./workspace";
import { createWorkflow, getWorkflow } from "./workflows";

/** Roadmap 9.4 (AC-4, first half): a person describes a goal, reads a stored draft with the reason
 * for each step, and creates the workflow from it. The Architect here is the stack's fake agent,
 * which hands in a canned draft through the real `architect.propose_ops` and validator. */

test("a goal becomes a valid draft, then a workflow whose steps say why they are there", async ({
  page,
  request,
}) => {
  const name = `E2E draft ${Date.now()}`;
  const id = name.toLowerCase().replaceAll(" ", "-");

  await page.goto("/templates");
  const card = page.getByTestId("describe-goal-card");
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: /goal for the Architect/ }).click();

  const sheet = page.getByTestId("goal-sheet");
  await sheet.getByLabel("Goal").fill("Document the repo and open a PR after my approval");
  await sheet.getByRole("combobox", { name: "Repository" }).click();
  await page.getByRole("option", { name: new RegExp(DOCS_DEMO) }).click();
  await sheet.getByLabel("Name").fill(name);
  await sheet.getByRole("button", { name: "Draft workflow" }).click();

  // The draft page opens at once; a worker takes it a moment later.
  await expect(page).toHaveURL(/\/workflows\/drafts\/[0-9a-f-]{36}$/);
  await expect(
    page.getByRole("heading", { level: 1, name: /Document the repo and open a PR/ }),
  ).toBeVisible();
  await expect(page.getByText("Valid", { exact: true })).toBeVisible({ timeout: 60_000 });

  // Each step says why it serves the goal, as text.
  const steps = page.getByRole("list", { name: "Steps of the draft" });
  await expect(
    steps.getByText("Reads the repo first, so the later steps work from facts."),
  ).toBeVisible();
  await expect(steps.getByText(/Turns what the scan found/)).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Activity" }).getByTestId("draft-event").first(),
  ).toBeVisible();

  await page.getByRole("button", { name: "Create workflow" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Name")).toHaveValue(name);
  await dialog.getByRole("button", { name: "Create workflow" }).click();

  // The canvas opens on the version the draft made, and the side panel shows the reason.
  // The conversation goes on on the canvas, with the draft's thread open (9.5).
  await expect(page).toHaveURL(new RegExp(`/workflows/${id}\\?architect=1$`));
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  const stored = await getWorkflow(request, id);
  expect(stored.version).toBe(2);
  expect(stored.base_version).toBe(1);
  expect(stored.spec.root.steps.map((s) => s.id)).toEqual(["scan", "write"]);

  await page.getByRole("button", { name: "Edit parameters of scan" }).click();
  await expect(page.getByTestId("node-panel").getByLabel("Rationale")).toHaveValue(
    "Reads the repo first, so the later steps work from facts.",
  );
});

test("a step with no reason is sent back, and the page shows the round it cost", async ({
  page,
  request,
}) => {
  const draftId = await askDraft(request, {
    goal: "Document the repo [fake:repair]",
    base: { name: `E2E repair ${Date.now()}` },
  });
  const draft = await finishedDraft(request, draftId);
  expect(draft.status).toBe("valid");
  expect(draft.rounds).toHaveLength(2);

  await page.goto(`/workflows/drafts/${draftId}`);

  await expect(page.getByText("2 of 3")).toBeVisible();
  await expect(page.getByText("Valid", { exact: true })).toBeVisible();
});

test("a draft is listed on the workflows page and links to its page", async ({ page, request }) => {
  const goal = `E2E listed draft ${Date.now()}`;
  const draftId = await askDraft(request, { goal, base: { name: goal } });
  await finishedDraft(request, draftId);

  await page.goto("/workflows");

  const drafts = page.getByRole("region", { name: "Drafts" });
  await expect(drafts).toBeVisible();
  await drafts.getByRole("link", { name: goal }).filter({ visible: true }).first().click();
  await expect(page).toHaveURL(new RegExp(`/workflows/drafts/${draftId}$`));
});

test("a draft of a changed workflow is refused when the workflow moved on, and nothing is saved", async ({
  page,
  request,
}) => {
  const workflowId = `e2e-stale-${Date.now()}`;
  await createWorkflow(request, {
    spec_version: "0",
    id: workflowId,
    name: "Stale base",
    root: {
      type: "sequence",
      id: "main",
      steps: [
        { type: "agent", id: "plan", role: "Planner", instructions: "Plan." },
        { type: "agent", id: "ship", role: "Shipper", instructions: "Ship." },
      ],
    },
  });
  const draftId = await askDraft(request, {
    goal: "Add a review step before shipping",
    base: { workflow_id: workflowId },
  });
  expect((await finishedDraft(request, draftId)).status).toBe("valid");
  // Someone changes the workflow after the draft was made.
  const moved = await request.patch(`${apiURL}/workflows/${workflowId}`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      base_version: 1,
      ops: [{ op: "setParam", node_id: "plan", path: "role", value: "Lead planner" }],
    },
  });
  expect(moved.status()).toBe(201);

  await page.goto(`/workflows/drafts/${draftId}`);
  await page.getByRole("button", { name: "Create workflow" }).click();

  const refusal = page.getByTestId("accept-refusal");
  await expect(refusal).toContainText("Nothing was saved");
  await expect(refusal.getByRole("button", { name: "Draft again" })).toBeVisible();
  expect((await getWorkflow(request, workflowId)).version).toBe(2);
});

test("a goal a template fits is drafted from it, with the platform's estimate", async ({
  page,
  request,
}) => {
  const draftId = await askDraft(request, {
    goal: "Document every module of the repo and open a PR after my approval",
    base: { name: `E2E template ${Date.now()}` },
  });
  const draft = await finishedDraft(request, draftId);
  expect(draft.status).toBe("valid");

  await page.goto(`/workflows/drafts/${draftId}`);
  await expect(page.getByText("Valid", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/Based on Generate docs/)).toBeVisible();
  await expect(page.getByText("Estimated cost")).toBeVisible();
  await expect(page.getByText("Estimated time")).toBeVisible();
  await expect(page.getByTestId("estimate-basis")).toContainText("list prices");
});

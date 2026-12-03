import { expect, test } from "@playwright/test";

import { DOCS_DEMO } from "./connections";
import { chatWorkflow } from "./chat";
import { finishedDraft } from "./architect";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 9.7: the Architect's modes. The Architect here is the stack's fake agent. A Suggest only
 * (Manual) conversation answers in text even to a request that would get a proposal in the other
 * mode, and Draft and run is refused while the workspace has not turned it on (it is off by
 * default). The Autonomous run itself is checked in the real Copilot run recorded in findings.md. */

test("Draft and run is refused until the workspace allows it, and the goal sheet does not offer it", async ({
  page,
  request,
}) => {
  const response = await request.post(`${apiURL}/architect/drafts`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      repo: DOCS_DEMO,
      provider: "claude",
      goal: "Document the repo",
      base: { name: `E2E auto ${Date.now()}` },
      mode: "autonomous",
      budget_usd: 2,
    },
  });
  expect(response.status()).toBe(422);
  expect(JSON.stringify(await response.json())).toContain("autonomous_disabled");

  await page.goto("/templates");
  await page
    .getByTestId("describe-goal-card")
    .getByRole("button", { name: /goal for the Architect/ })
    .click();
  const sheet = page.getByTestId("goal-sheet");
  await expect(sheet.getByRole("tab", { name: "Draft for review" })).toBeVisible();
  await expect(sheet.getByRole("tab", { name: "Build it yourself" })).toBeVisible();
  await expect(sheet.getByRole("tab", { name: "Draft and run" })).toHaveCount(0);
});

test("a Suggest only conversation answers in text and never proposes", async ({
  page,
  request,
}) => {
  const id = await chatWorkflow(request);
  const started = await request.post(`${apiURL}/architect/threads`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      message: "add a reviewer before the PR",
      base: { workflow_id: id, base_version: 1 },
      workflow_id: id,
      repo: DOCS_DEMO,
      provider: "claude",
      mode: "manual",
    },
  });
  expect(started.status(), await started.text()).toBe(202);
  const turn = (await started.json()) as { id: string; mode: string };
  expect(turn.mode).toBe("manual");
  const finished = await finishedDraft(request, turn.id);
  expect(finished.status).toBe("answered");

  await page.goto(`/workflows/${id}?architect=1`);
  const pane = page.getByRole("complementary", { name: "Architect and parameters" });
  await expect(pane.getByTestId("thread-mode")).toHaveText("Suggest only");
  await expect(pane.getByTestId("architect-turn")).toHaveCount(1);
  await expect(pane.getByTestId("proposal-block")).toHaveCount(0);
});

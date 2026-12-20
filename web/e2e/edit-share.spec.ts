import { expect, test } from "@playwright/test";

import { mockEditShare } from "./edit-share-mock";
import { startRun, WRITER } from "./runs";
import { workflowFromTemplate } from "./workflows";

/** Done when (14.3): a gate approved with edits shows the share people edited on the run and in
 * its workflow's history (served by `edit-share-mock.ts`). */
test("the Edited tile shows the share and opens the workflow's history", async ({
  page,
  request,
}) => {
  const workflowId = await workflowFromTemplate(request, "generate-docs");
  const runId = await startRun(request, [WRITER], "E2E edit share");
  await mockEditShare(page, runId, workflowId);

  await page.goto(`/runs/${runId}`);
  const tile = page.getByRole("region", { name: "Run figures" });
  await expect(tile.getByTestId("run-edited")).toHaveText("27%", { timeout: 30_000 });
  await expect(tile.getByText("3 of 11 lines · 1 file")).toBeVisible();

  await tile.getByTestId("run-edited").click();
  await expect(page).toHaveURL(new RegExp(`/workflows/${workflowId}\\?history=1`));
  const history = page.getByRole("dialog", { name: "History" });
  await expect(history.getByText("Last 30 days")).toBeVisible();
  await expect(history.getByText("All time")).toBeVisible();
  await expect(history.getByTestId("share-weeks").getByRole("listitem")).toHaveCount(2);
  await expect(history.getByTestId("version-share")).toHaveText("Edited 20% · 3 runs");
});

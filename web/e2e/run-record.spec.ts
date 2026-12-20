import { expect, test } from "@playwright/test";

import {
  apiURL,
  PLANS_WITH_RECORD,
  startReviewRun,
  startRun,
  WRITER,
  withPlans,
  withRecordEvent,
} from "./runs";

/** Done when (14.5): the gate offers the run record as its own item, unticked; approving without
 * it sends no `approve_writes`; the run shows that the record was not pushed. */
test("the gate offers the record unticked, and approving without it sends no approve_writes", async ({
  page,
  request,
}) => {
  const runId = await startReviewRun(request, `Record ${Date.now().toString(36)}`);
  await withPlans(page, PLANS_WITH_RECORD);

  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  const cards = review.getByTestId("write-plan");
  await expect(cards).toHaveCount(2, { timeout: 30_000 });
  const record = cards.nth(1);
  await expect(record).toContainText("Push the run record");
  await expect(record.getByRole("heading", { name: "Run record" })).toBeVisible();
  await expect(record.getByTestId("plan-public-warning")).toContainText("anyone can read");
  const box = record.getByRole("checkbox", { name: /Also do this when I approve/ });
  await expect(box).not.toBeChecked();

  const approval = page.waitForRequest(
    (r) => r.url().endsWith(`/runs/${runId}/approvals`) && r.method() === "POST",
  );
  await review.getByRole("button", { name: /^Approve/ }).click();
  expect((await approval).postDataJSON()).not.toHaveProperty("approve_writes");
});

test("ticking the record sends its write id", async ({ page, request }) => {
  const runId = await startReviewRun(request, `Record tick ${Date.now().toString(36)}`);
  await withPlans(page, PLANS_WITH_RECORD);
  // The stack's fake tools plan no record, so the API would refuse the id: answer for it.
  await page.route(`**/runs/${runId}/approvals`, (route) =>
    route.fulfill({
      status: 202,
      json: { run_id: runId, node_id: "approve", decision: "approve" },
    }),
  );

  await page.goto(`/inbox?run=${runId}`);
  const review = page.getByTestId("inbox-review").filter({ visible: true });
  await expect(review.getByTestId("write-plan")).toHaveCount(2, { timeout: 30_000 });
  await review.getByRole("checkbox", { name: /Also do this when I approve/ }).check();
  const approval = page.waitForRequest(
    (r) => r.url().endsWith(`/runs/${runId}/approvals`) && r.method() === "POST",
  );
  await review.getByRole("button", { name: /^Approve/ }).click();
  expect((await approval).postDataJSON()).toMatchObject({ approve_writes: ["run_record"] });
  await request.post(`${apiURL}/runs/${runId}/cancel`);
});

test("a run whose record was not approved says it was not pushed", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER], `Record skipped ${Date.now().toString(36)}`);
  await withRecordEvent(page, "run_record_skipped", { reason: "not_approved" });
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-record-outcome")).toHaveText(
    "Run record not pushed (not approved)",
    { timeout: 60_000 },
  );
});

test("a failed push is a warning on a completed run", async ({ page, request }) => {
  const runId = await startRun(request, [WRITER], `Record failed ${Date.now().toString(36)}`);
  await withRecordEvent(page, "run_record_failed", {
    code: "retries_exhausted",
    message: "the branch kept moving",
  });
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-banner")).toContainText("The run record was not pushed", {
    timeout: 60_000,
  });
  await expect(page.getByTestId("run-banner")).toContainText("The run itself completed");
});

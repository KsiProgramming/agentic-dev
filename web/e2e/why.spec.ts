import { expect, test } from "@playwright/test";

import { mockWhyGate, turnsAsked, WHY_RUN } from "./why-mock";

/** Done when (14.2): an approver opens the turn behind any hunk from the review without leaving
 * it. The gate is served by the page's own routes (`why-mock.ts`): what is checked is the review,
 * not a worker. */
test("the turn behind a hunk opens from the Inbox review, by mouse and by keyboard", async ({
  page,
}) => {
  await mockWhyGate(page);
  await page.goto(`/inbox?run=${WHY_RUN}`);
  const inbox = page.getByTestId("inbox-review").filter({ visible: true });
  await inbox.getByRole("button", { name: /^Review \d+ file/ }).click();

  const review = page.getByTestId("gate-review");
  await expect(review.locator(".monaco-diff-editor")).toBeVisible({ timeout: 30_000 });
  // A quiet marker above each hunk, with the note as text.
  const zones = review.locator("[data-why-zone]");
  await expect(zones).toHaveCount(2, { timeout: 30_000 });
  // The note is the agent's words: markup stays text.
  await expect(zones.nth(1)).toContainText("Taxes and shipping, as the <i>ticket</i> asks");
  await expect(zones.nth(1).locator("i")).toHaveCount(0);
  await expect(zones.nth(1)).toContainText("2 turns");
  await expect(zones.first()).toHaveAttribute("role", "note");

  // The list is the keyboard path: one row a hunk.
  const rows = review.getByTestId("why-row");
  await expect(rows).toHaveCount(2);
  await rows.nth(1).getByRole("button", { name: "Open turn" }).focus();
  await page.keyboard.press("Enter");

  const panel = review.getByTestId("turn-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("heading", { name: /Turn of writer/ })).toBeFocused();
  await expect(panel.getByTestId("turn-body")).toContainText("Taxes and shipping");
  // Agent text is text or sanitised Markdown: no markup is ever rendered.
  await expect(panel.getByTestId("turn-body").locator("b, i")).toHaveCount(0);
  await expect(panel.getByTestId("turn-body")).toContainText("<i>ticket</i>");
  await expect(panel.locator("[data-highlighted]")).toBeVisible();
  expect(turnsAsked).toEqual([21]);

  // Every turn that touched the hunk, newest first, each openable.
  const turns = panel.getByRole("navigation", { name: "Turns that touched these lines" });
  await expect(turns.getByRole("button")).toHaveCount(2);
  await turns.getByRole("button").nth(1).click();
  await expect(panel.getByTestId("turn-body")).toContainText("First draft of the totals");
  expect(turnsAsked).toEqual([21, 15]);

  // Esc closes the panel first, then the sheet. The page is never left.
  await panel.getByRole("heading").focus();
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(review).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(review).toBeHidden();
  expect(new URL(page.url()).pathname).toBe("/inbox");

  // And by mouse, from the first hunk's row.
  await inbox.getByRole("button", { name: /^Review \d+ file/ }).click();
  await review.getByTestId("why-row").first().getByRole("button", { name: "Open turn" }).click();
  await expect(review.getByTestId("turn-body")).toContainText("Total is the sum of the items");
});

test("below 1024 px the turn replaces the diff, and Back returns to it", async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 900 });
  await mockWhyGate(page);
  await page.goto(`/inbox?run=${WHY_RUN}`);
  await page
    .getByTestId("inbox-review")
    .filter({ visible: true })
    .getByRole("button", { name: /^Review \d+ file/ })
    .click();
  const review = page.getByTestId("gate-review");
  await expect(review.locator("[data-why-zone]")).toHaveCount(2, { timeout: 30_000 });

  await review.getByRole("button", { name: /^Why/ }).click();
  await review.getByTestId("why-row").first().getByRole("button", { name: "Open turn" }).click();
  await expect(review.getByTestId("turn-panel")).toBeVisible();
  await expect(review.getByTestId("diff")).toBeHidden();
  await review.getByRole("button", { name: "Back to the diff" }).click();
  await expect(review.getByTestId("turn-panel")).toBeHidden();
  await expect(review.getByTestId("diff")).toBeVisible();
});

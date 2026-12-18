import { expect, test } from "@playwright/test";

import { DOCS_DEMO_URL, FAILING, REPO_WRITER, startRun } from "./runs";

/** Done when (14.1): the commits a run's writer made carry the run's trailers, the changes sheet
 * lists them, and `⌘K` opens the run from a pasted `Agentic-Run` line or trailer block. A failed
 * run keeps its sandbox, so its changes sheet is there to open (as in kept-sandbox.spec.ts). */
test("a writer's commits show their trailers, and a pasted trailer block opens the run", async ({
  page,
  request,
}) => {
  test.setTimeout(150_000);
  const name = `Trailers ${Date.now().toString(36)}`;
  const runId = await startRun(request, [REPO_WRITER, FAILING], name, DOCS_DEMO_URL);
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-banner")).toHaveAttribute("data-kind", "failed", {
    timeout: 60_000,
  });
  await page.getByTestId("run-sandbox").getByRole("button", { name: "View changes" }).click();

  const commits = page.getByTestId("commits-list");
  await expect(commits).toBeVisible({ timeout: 30_000 });
  await expect(commits.getByRole("link", { name: "writer" })).toHaveAttribute(
    "href",
    `/runs/${runId}?step=writer`,
  );
  await commits.getByText("Trailers").first().click();
  await expect(commits.getByText(`Agentic-Run: ${runId}`).first()).toBeVisible();
  await expect(commits.getByText("Agentic-Node: writer").first()).toBeVisible();
  await expect(
    commits
      .getByText(/Agentic-Workflow: e2e-layout@/)
      .or(commits.getByText("Agentic-Workflow: inline"))
      .first(),
  ).toBeVisible();

  for (const pasted of [
    `Agentic-Run: ${runId}`,
    `Agentic-Run: ${runId}\nAgentic-Workflow: inline\nAgentic-Node: writer`,
  ]) {
    await page.goto("/runs");
    await page.keyboard.press("Control+k");
    const dialog = page.getByRole("dialog", { name: "Command palette" });
    // A one-line input joins the lines of a pasted block, as a browser does.
    await dialog.getByRole("combobox").fill(pasted.replaceAll("\n", ""));
    await dialog
      .getByRole("option", { name: /Open run|Add|Trailers/ })
      .first()
      .click();
    await expect(page).toHaveURL(new RegExp(`/runs/${runId}$`));
  }
});

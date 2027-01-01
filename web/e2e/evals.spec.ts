import { expect, test, type APIRequestContext } from "@playwright/test";

import { gatedWorkflow } from "./gate";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 17.4: two evaluated versions of a workflow, read on the Evals page, and a built-in
 * template's recordings. */

async function evaluate(request: APIRequestContext, id: string, version: number): Promise<void> {
  const params = { workspace_id: e2eWorkspaceId() };
  const started = await request.post(`${apiURL}/workflows/${id}/evaluations`, {
    params,
    data: { version, target: "composite" },
  });
  expect(started.status(), await started.text()).toBe(201);
  const { id: evaluation } = (await started.json()) as { id: string };
  await expect
    .poll(
      async () => {
        const found = await request.get(`${apiURL}/workflows/${id}/evaluations/${evaluation}`, {
          params,
        });
        return ((await found.json()) as { status: string }).status;
      },
      { timeout: 120_000 },
    )
    .toBe("completed");
}

test("a workflow's two evaluated versions show their score and cost, and open to their runs", async ({
  page,
  request,
}) => {
  // Longer than the evaluation's own wait.
  test.setTimeout(180_000);
  const { id } = await gatedWorkflow(request, "evals");
  // Version 1 was never evaluated: evaluating version 2 runs its cases on both.
  await evaluate(request, id, 2);

  await page.goto("/evals");
  const listed = page.locator(`[data-eval="workflow:${id}"]`).filter({ visible: true });
  await expect(listed).toContainText("Version 2");
  await expect(listed).toContainText("1 of 1");
  await listed.getByRole("link").click();

  await expect(page).toHaveURL(new RegExp(`/evals/workflows/${id}$`));
  await expect(page.getByRole("img", { name: /^Score over 2 versions/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /^Cost per passing case over 2/ })).toBeVisible();
  const versions = page.getByRole("table", { name: "Versions" });
  for (const n of [1, 2]) {
    const row = versions.locator(`[data-version="${n}"]`);
    await expect(row).toContainText("1 of 1");
    await expect(row).toContainText("100%");
  }
  const toggle = versions.getByRole("button", { name: "Version 2" });
  await toggle.focus();
  await page.keyboard.press("Enter");
  const item = versions.locator('[data-case="writes-notes"]');
  await expect(item).toContainText("Sealed");
  await expect(item).toContainText("Passed");
  await item.getByRole("link").first().click();
  await expect(page).toHaveURL(/\/runs\/[0-9a-f-]{36}$/);
});

test("the golden cases sheet links to the scores", async ({ page, request }) => {
  const { id } = await gatedWorkflow(request, "evals-link");
  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Golden cases" }).click();
  await page.getByRole("link", { name: "Scores over versions" }).click();

  await expect(page).toHaveURL(new RegExp(`/evals/workflows/${id}$`));
  await expect(page.getByText("Not evaluated yet.")).toBeVisible();
});

test("a built-in template shows one row per recording", async ({ page }) => {
  await page.goto("/evals");
  const listed = page.locator('[data-eval="template:generate-docs"]').filter({ visible: true });
  await listed.getByRole("link", { name: "Generate docs" }).click();

  await expect(page.getByRole("heading", { level: 1, name: "Generate docs" })).toBeVisible();
  const versions = page.getByRole("table", { name: "Versions" });
  await expect(versions.locator("[data-version]").nth(2)).toBeVisible();
  await expect(versions).toContainText("Cases changed");
});

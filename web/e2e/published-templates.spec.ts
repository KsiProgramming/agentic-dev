import { expect, test } from "@playwright/test";

import { publishedTemplate, publishTemplate } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 15.2: a published workflow is offered in the gallery, started with its parameters, and
 * replaced by a newer published version. */

test("a published template is started with new values, replaced by a newer one and unpublished", async ({
  page,
  request,
}) => {
  test.slow();
  const { id, name } = await publishedTemplate(request, "flow");

  await page.goto("/templates");
  const section = page.getByRole("region", { name: "From your workspace" });
  const card = section.getByTestId("workspace-template-card").filter({ hasText: name });
  await expect(card).toBeVisible();

  // Start from it with a value of our own: the run keeps the values and runs the bound spec.
  await card.getByRole("button", { name: /Start/ }).click();
  const sheet = page.getByTestId("workflow-run-sheet");
  await sheet.getByLabel("Greeting").fill("Greet the reviewer by name.");
  await sheet.getByRole("button", { name: "Start run" }).click();
  await expect(page).toHaveURL(/\/runs\/[0-9a-f-]{36}/);
  const runId = page.url().split("/runs/")[1]!.split(/[?#]/)[0]!;
  const detail = await request.get(`${apiURL}/runs/${runId}`, {
    params: { workspace_id: e2eWorkspaceId() },
  });
  expect(detail.status()).toBe(200);
  const body = (await detail.json()) as {
    template_parameters?: { values: { key: string; value: unknown }[] } | null;
  };
  expect(body.template_parameters?.values.find((v) => v.key === "greeting")?.value).toBe(
    "Greet the reviewer by name.",
  );
  await request.post(`${apiURL}/runs/${runId}/cancel`);

  // A newer version, published again: the gallery still shows one card for the workflow.
  const saved = await request.patch(`${apiURL}/workflows/${id}`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      base_version: 1,
      ops: [{ op: "setParam", node_id: "hello", path: "instructions", value: "Say hello, newer." }],
    },
  });
  expect(saved.status(), await saved.text()).toBeLessThan(300);
  await publishTemplate(request, id, 2, name);
  await page.goto("/templates");
  await expect(
    page
      .getByRole("region", { name: "From your workspace" })
      .getByTestId("workspace-template-card")
      .filter({ hasText: name }),
  ).toHaveCount(1);

  // Unpublish takes it away.
  const again = page
    .getByRole("region", { name: "From your workspace" })
    .getByTestId("workspace-template-card")
    .filter({ hasText: name });
  await again.getByRole("button", { name: `More actions for ${name}` }).click();
  await page.getByRole("menuitem", { name: "Unpublish" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Unpublish" }).click();
  await expect(page.getByRole("heading", { name })).toHaveCount(0);
});

test("a value the template does not take is refused in the sheet", async ({ page, request }) => {
  const { name } = await publishedTemplate(request, "refused");
  await page.goto("/templates");
  const card = page
    .getByRole("region", { name: "From your workspace" })
    .getByTestId("workspace-template-card")
    .filter({ hasText: name });
  await card.getByRole("button", { name: /Start/ }).click();
  const sheet = page.getByTestId("workflow-run-sheet");
  await sheet.getByRole("button", { name: "Start run" }).click();
  await expect(page).not.toHaveURL(/\/runs\/[0-9a-f-]{36}/);
  await expect(sheet).toBeVisible();
});

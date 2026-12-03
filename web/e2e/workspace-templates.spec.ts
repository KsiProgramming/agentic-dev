import { expect, test } from "@playwright/test";

import { endedRunEvents } from "./runs";
import { createWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 9.9: a stored workflow that ran well and was rated useful is offered as a template. */

test("a workflow three runs and two ups made good is offered, started from and hidden", async ({
  page,
  request,
}) => {
  test.slow(); // three runs, then four page loads
  const id = `e2e-learned-${Date.now()}`;
  const name = `E2E learned ${Date.now()}`;
  await createWorkflow(request, {
    spec_version: "0",
    id,
    name,
    description: "Says hello, and has been rated useful.",
    root: {
      type: "sequence",
      id: "main",
      steps: [{ type: "agent", id: "hello", role: "Greeter", instructions: "Say hello." }],
    },
  });
  const workspace_id = e2eWorkspaceId();

  const runIds: string[] = [];
  for (let i = 0; i < 3; i++) {
    const started = await request.post(`${apiURL}/runs`, {
      data: { stored_workflow: { id, version: 1 }, input: "hello", workspace_id },
    });
    expect(started.status(), await started.text()).toBe(202);
    const runId = ((await started.json()) as { run_id: string }).run_id;
    const events = await endedRunEvents(request, runId);
    expect(events.at(-1)?.type).toBe("run_completed");
    runIds.push(runId);
  }

  // Not offered yet: three completed runs, but nobody found them useful.
  await page.goto("/templates");
  await expect(page.getByTestId("template-card").first()).toBeVisible();
  await expect(page.getByRole("heading", { name })).toHaveCount(0);

  // Two people's worth of "useful", in the console.
  await page.goto(`/runs/${runIds[0]}`);
  await page.getByRole("button", { name: "Rate this run useful" }).click();
  await page
    .getByRole("dialog", { name: "Rate this run useful" })
    .getByRole("button", { name: "Save rating" })
    .click();
  await expect(page.getByTestId("run-rating-given")).toHaveText("Rated useful");
  const second = await request.put(`${apiURL}/runs/${runIds[1]}/rating`, {
    params: { workspace_id },
    data: { value: "up", note: null },
  });
  expect(second.status(), await second.text()).toBe(200);

  // The card appears under "From your workspace", with why.
  await page.goto("/templates");
  const section = page.getByRole("region", { name: "From your workspace" });
  const card = section.getByTestId("workspace-template-card").filter({ hasText: name });
  await expect(card).toBeVisible();
  await expect(card.getByTestId("template-evidence")).toHaveText(
    "3 of 3 runs completed · 2 rated useful",
  );
  await expect(card.getByText(`${id} · version 1`)).toBeVisible();

  // Start from it: the new run is a run of that stored version.
  await card.getByRole("button", { name: /Start/ }).click();
  const sheet = page.getByTestId("workflow-run-sheet");
  await expect(sheet.getByText(`Runs version 1 of ${id}.`)).toBeVisible();
  await sheet.getByRole("button", { name: "Start run" }).click();
  await expect(page).toHaveURL(/\/runs\/[0-9a-f-]{36}/);
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

  // Hide takes the card away, and it stays away.
  await page.goto("/templates");
  const again = page
    .getByRole("region", { name: "From your workspace" })
    .getByTestId("workspace-template-card")
    .filter({ hasText: name });
  await again.getByRole("button", { name: `More actions for ${name}` }).click();
  await page.getByRole("menuitem", { name: "Hide" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Hide" }).click();
  await expect(page.getByRole("heading", { name })).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("template-card").first()).toBeVisible();
  await expect(page.getByRole("heading", { name })).toHaveCount(0);
});

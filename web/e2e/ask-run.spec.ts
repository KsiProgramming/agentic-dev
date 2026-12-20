import { expect, test } from "@playwright/test";

import { mockQuestions } from "./ask-run-mock";
import { apiURL, startRun, WRITER } from "./runs";

/** Done when (14.4): a question about a run opens from its header, is answered with a link to a
 * turn it used, and the link shows that turn in the console (the answers are served by
 * `ask-run-mock.ts`). */
test("asking about a run shows an answer whose turn link opens the Activity tab", async ({
  page,
  request,
}) => {
  const runId = await startRun(request, [WRITER], "E2E ask");
  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("run-status")).toContainText("Succeeded", { timeout: 30_000 });

  // The writer's first turn, by the seq of one of its events.
  const events = (await (await request.get(`${apiURL}/runs/${runId}/events`)).json()) as {
    items?: { seq: number; node_id: string | null; type: string }[];
  };
  const list = Array.isArray(events) ? events : (events.items ?? []);
  const seq = list.find((e) => e.node_id === "writer" && e.type !== "node_started")!.seq;
  await mockQuestions(page, runId, { seq, step: "writer" });
  await page.reload();

  await page.getByRole("button", { name: "Ask about this run" }).click();
  const sheet = page.getByTestId("ask-run");
  await expect(sheet.getByText("Ask why a step did what it did.")).toBeVisible();
  const box = sheet.getByRole("textbox", { name: "Your question about this run" });
  await box.fill("What did the writer do?");
  await box.press("Enter");

  const link = sheet.getByRole("link", { name: `turn ${seq}` }).first();
  await expect(link).toBeVisible();
  await expect(sheet.getByText("[turn 99999]")).toBeVisible();
  await link.click();

  await expect(page).toHaveURL(new RegExp(`tab=activity&turn=${seq}`));
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("agent-turn").first()).toHaveAttribute("aria-current", "location");
});

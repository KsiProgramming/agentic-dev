import { expect, test, type APIRequestContext } from "@playwright/test";

import { DOCS_DEMO_URL, endedRunEvents } from "./runs";
import { createWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** Roadmap 17.3: a golden case saved from a run keeps a version that no longer writes its file
 * from being published, and lets the restored version through. */

const WRITER = {
  type: "agent",
  id: "writer",
  role: "Writer",
  instructions: "[fake:write-notes] Write NOTES.md and commit it.",
  tools: ["repo.write_file", "repo.commit"],
};
const SUMMARY = { type: "agent", id: "summary", role: "Editor", instructions: "Summarise." };

async function changeVersion(
  request: APIRequestContext,
  id: string,
  path: string,
  data: object,
): Promise<void> {
  const changed = await request[path === "" ? "patch" : "post"](
    `${apiURL}/workflows/${id}${path}`,
    { params: { workspace_id: e2eWorkspaceId() }, data },
  );
  expect(changed.status(), await changed.text()).toBeLessThan(300);
}

test("a golden case saved from a run stops a version that no longer writes its file", async ({
  page,
  request,
}) => {
  test.slow();
  const stamp = Date.now();
  const id = `e2e-gate-${stamp}`;
  await createWorkflow(request, {
    spec_version: "0",
    id,
    name: `E2E gate ${stamp}`,
    root: { type: "sequence", id: "main", steps: [WRITER, SUMMARY] },
  });
  const started = await request.post(`${apiURL}/runs`, {
    data: {
      stored_workflow: { id, version: 1 },
      input: "Write the notes",
      workspace_id: e2eWorkspaceId(),
      repo: { url: DOCS_DEMO_URL },
    },
  });
  expect(started.status(), await started.text()).toBe(202);
  const { run_id: runId } = (await started.json()) as { run_id: string };
  await endedRunEvents(request, runId);
  await changeVersion(request, id, "/publish", { version: 1 });

  // Save the run as a case that expects the file it wrote.
  await page.goto(`/runs/${runId}`);
  await page.getByRole("button", { name: "Save as golden case" }).click();
  const save = page.getByTestId("save-case-sheet");
  const notes = save.getByRole("checkbox", { name: "NOTES.md" });
  await expect(notes).not.toBeChecked();
  await notes.check();
  await save.getByLabel("Name").fill("writes-notes");
  await save.getByRole("button", { name: "Save case" }).click();
  await expect(save).toBeHidden();

  // Version 2 no longer writes the file.
  await changeVersion(request, id, "", {
    base_version: 1,
    ops: [{ op: "removeNode", node_id: "writer" }],
  });
  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Publish version 2" }).click();
  const dialog = page.getByRole("alertdialog");
  const gate = dialog.getByTestId("gate-result");
  await expect(gate).toContainText("has not been evaluated");
  await gate.getByRole("button", { name: "Run cases" }).click();
  await expect(gate).toContainText("does worse", { timeout: 90_000 });
  await expect(gate.getByTestId("gate-case-writes-notes")).toBeVisible();
  await page.keyboard.press("Escape");

  // Restoring the step makes a version 3 that passes and is published.
  await changeVersion(request, id, "/restore", { version: 1, base_version: 2 });
  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Publish version 3" }).click();
  await gate.getByRole("button", { name: "Run cases" }).click();
  await expect(gate).toContainText("Passed its cases", { timeout: 90_000 });
  await dialog.getByRole("button", { name: "Publish", exact: true }).click();
  await expect(dialog).toBeHidden();
});

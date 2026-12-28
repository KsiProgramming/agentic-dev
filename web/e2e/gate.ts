import { expect, type APIRequestContext } from "@playwright/test";

import { DOCS_DEMO_URL, endedRunEvents } from "./runs";
import { createWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** A stored workflow with a run of its version 1 and a sealed golden case (17.3), whose
 * version 1 is published and whose version 2 is not evaluated. Returns its id and the run's. */
export async function gatedWorkflow(
  request: APIRequestContext,
  label: string,
): Promise<{ id: string; runId: string }> {
  const id = `e2e-gate-${label}-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
  await createWorkflow(request, {
    spec_version: "0",
    id,
    name: `E2E gate ${label} ${Date.now()}`,
    root: {
      type: "sequence",
      id: "main",
      steps: [
        {
          type: "agent",
          id: "writer",
          role: "Writer",
          instructions: "[fake:write-notes] Write NOTES.md and commit it.",
          tools: ["repo.write_file", "repo.commit"],
        },
      ],
    },
  });
  const params = { workspace_id: e2eWorkspaceId() };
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
  const published = await request.post(`${apiURL}/workflows/${id}/publish`, {
    params,
    data: { version: 1 },
  });
  expect(published.status(), await published.text()).toBeLessThan(300);
  const proposed = await request.post(`${apiURL}/workflows/${id}/cases/from-run`, {
    params,
    data: { run_id: runId },
  });
  expect(proposed.status(), await proposed.text()).toBe(200);
  const { case: proposal } = (await proposed.json()) as { case: object };
  const added = await request.post(`${apiURL}/workflows/${id}/cases`, {
    params,
    data: { case: { ...proposal, id: "writes-notes" }, sealed: true },
  });
  expect(added.status(), await added.text()).toBe(201);
  const changed = await request.patch(`${apiURL}/workflows/${id}`, {
    params,
    data: {
      base_version: 1,
      ops: [{ op: "setParam", node_id: "writer", path: "role", value: "Editor" }],
    },
  });
  expect(changed.status(), await changed.text()).toBeLessThan(300);
  return { id, runId };
}

import { expect, type APIRequestContext } from "@playwright/test";

import { apiURL, e2eWorkspaceId } from "./workspace";

/** Stores `spec` as version 1 of a workflow in the E2E workspace (5.1). */
export async function createWorkflow(request: APIRequestContext, spec: object): Promise<void> {
  const created = await request.post(`${apiURL}/workflows`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: { spec },
  });
  expect(created.status(), await created.text()).toBe(201);
}

/** Stores a template's workflow in the E2E workspace, or keeps the one already there. Returns
 * its id. */
export async function workflowFromTemplate(
  request: APIRequestContext,
  template: string,
): Promise<string> {
  const created = await request.post(`${apiURL}/workflows`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: { template: { id: template } },
  });
  const body = (await created.json()) as {
    workflow_id?: string;
    detail?: { workflow_id?: string };
  };
  const id = body.workflow_id ?? body.detail?.workflow_id;
  expect(id, JSON.stringify(body)).toBeTruthy();
  return id!;
}

/** The latest version of a workflow, or version `version`. */
export async function getWorkflow(
  request: APIRequestContext,
  workflowId: string,
  version?: number,
): Promise<{ version: number; base_version: number | null; spec: Spec; ops: unknown[] | null }> {
  const response = await request.get(`${apiURL}/workflows/${workflowId}`, {
    params: { workspace_id: e2eWorkspaceId(), ...(version ? { version } : {}) },
  });
  expect(response.status()).toBe(200);
  return response.json();
}

export interface Spec {
  id: string;
  name: string;
  root: { type: string; id: string; steps: { id: string; type: string }[] };
}

/** A one-agent workflow with a "Greeting" text parameter bound to the agent's instructions and
 * a "Rounds" whole number bound to a loop's `max_iterations`, published as a template (15.2).
 * Returns its id, name and the published version's number. */
export async function publishedTemplate(
  request: APIRequestContext,
  label: string,
): Promise<{ id: string; name: string }> {
  const stamp = Date.now();
  const id = `e2e-published-${label}-${stamp}`;
  const name = `E2E published ${label} ${stamp}`;
  await createWorkflow(request, publishableSpec(id, name, "Say hello."));
  await publishTemplate(request, id, 1, name);
  return { id, name };
}

export function publishableSpec(id: string, name: string, instructions: string): object {
  return {
    spec_version: "0",
    id,
    name,
    description: "Greets, in a loop of two rounds.",
    root: {
      type: "sequence",
      id: "main",
      steps: [
        { type: "agent", id: "hello", role: "Greeter", instructions },
        {
          type: "loop",
          id: "again",
          max_iterations: 2,
          until: "true",
          body: { type: "agent", id: "second", role: "Greeter", instructions: "Say it again." },
        },
      ],
    },
  };
}

/** Publishes `version` of a workflow with the two parameters above. */
export async function publishTemplate(
  request: APIRequestContext,
  workflowId: string,
  version: number,
  name: string,
): Promise<void> {
  const published = await request.post(`${apiURL}/workflows/${workflowId}/template`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      version,
      name,
      description: "A greeting you tune when you start it.",
      icon: "file-text",
      parameters: [
        {
          key: "greeting",
          title: "Greeting",
          required: true,
          targets: [{ node_id: "hello", path: "instructions" }],
        },
        {
          key: "rounds",
          title: "Rounds",
          required: false,
          targets: [{ node_id: "again", path: "max_iterations" }],
        },
      ],
    },
  });
  expect(published.status(), await published.text()).toBe(201);
}

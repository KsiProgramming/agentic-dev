import { expect, type APIRequestContext } from "@playwright/test";

import { askDraft, finishedDraft } from "./architect";
import { apiURL, e2eWorkspaceId } from "./workspace";
import { createWorkflow } from "./workflows";

/** A stored two-step workflow for the Architect's chat to talk about (9.5). Returns its id. */
export async function chatWorkflow(request: APIRequestContext): Promise<string> {
  const id = `e2e-chat-${Date.now()}-${Math.floor(Math.random() * 1000)}`;
  await createWorkflow(request, {
    spec_version: "0",
    id,
    name: "Chat flow",
    root: {
      type: "sequence",
      id: "main",
      steps: [
        { type: "agent", id: "plan", role: "Planner", instructions: "Plan." },
        { type: "agent", id: "ship", role: "Shipper", instructions: "Ship." },
      ],
    },
  });
  return id;
}

/** A finished goal draft on `workflowId`: its thread is the workflow's conversation. Returns the
 * draft's id. */
export async function conversationOn(
  request: APIRequestContext,
  workflowId: string,
): Promise<string> {
  const draftId = await askDraft(request, {
    goal: "Make it review things",
    base: { workflow_id: workflowId },
  });
  expect((await finishedDraft(request, draftId)).status).toBe("valid");
  return draftId;
}

/** Sends a chat message on the draft's thread through the API, on the stack's fake agents.
 * Returns the turn's id. */
export async function askMessage(
  request: APIRequestContext,
  draftId: string,
  workflowId: string,
  message: string,
  baseVersion = 1,
): Promise<string> {
  const response = await request.post(`${apiURL}/architect/drafts/${draftId}/messages`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: { message, base: { workflow_id: workflowId, base_version: baseVersion } },
  });
  expect(response.status(), await response.text()).toBe(202);
  return ((await response.json()) as { id: string }).id;
}

/** A workflow with a finished chat proposal on it, so a page can open it with the chat and the
 * proposal shown. Returns the workflow's id. */
export async function workflowWithProposal(request: APIRequestContext): Promise<string> {
  const id = await chatWorkflow(request);
  const first = await conversationOn(request, id);
  const turn = await askMessage(request, first, id, "add a reviewer before the PR");
  expect((await finishedDraft(request, turn)).status).toBe("valid");
  return id;
}

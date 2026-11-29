import { expect, type APIRequestContext } from "@playwright/test";

import { DOCS_DEMO } from "./connections";
import { apiURL, e2eWorkspaceId } from "./workspace";

export interface DraftBody {
  goal: string;
  base: { name: string } | { workflow_id: string; base_version?: number };
}

interface DraftState {
  id: string;
  status: string;
  rounds: unknown[];
  base: { base_version: number | null };
}

/** Asks the Architect for a draft through the API (9.4), on the stack's fake agents. Returns its
 * id. */
export async function askDraft(request: APIRequestContext, body: DraftBody): Promise<string> {
  const response = await request.post(`${apiURL}/architect/drafts`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: { repo: DOCS_DEMO, provider: "claude", ...body },
  });
  expect(response.status(), await response.text()).toBe(202);
  return ((await response.json()) as DraftState).id;
}

/** The draft, once a worker has ended it. */
export async function finishedDraft(
  request: APIRequestContext,
  draftId: string,
): Promise<DraftState> {
  let draft: DraftState | undefined;
  await expect
    .poll(
      async () => {
        const response = await request.get(`${apiURL}/architect/drafts/${draftId}`, {
          params: { workspace_id: e2eWorkspaceId() },
        });
        expect(response.status()).toBe(200);
        draft = (await response.json()) as DraftState;
        return draft.status;
      },
      { timeout: 60_000 },
    )
    .not.toMatch(/^(queued|running)$/);
  return draft!;
}

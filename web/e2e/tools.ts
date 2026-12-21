import { expect, type APIRequestContext } from "@playwright/test";

import { apiURL, e2eWorkspaceId } from "./workspace";

/** A published HTTP tool on a connection nobody calls (an address that is never reached), for the
 * screens that only show tools (a11y, layout). Made once per stack; a second call keeps it. */
export const SHOWN_TOOL = "e2e-shown";

export async function ensureShownTool(request: APIRequestContext): Promise<string> {
  const params = { workspace_id: e2eWorkspaceId() };
  const connection = await request.post(`${apiURL}/tool-connections`, {
    params,
    data: {
      connection_id: "e2e-shown",
      name: "E2E shown",
      kind: "http",
      base_url: "https://tools.e2e.example",
      auth: "bearer",
      secret: "e2e-not-a-real-token",
    },
  });
  expect([201, 409], await connection.text()).toContain(connection.status());
  const created = await request.post(`${apiURL}/tools`, {
    params,
    data: {
      tool_id: SHOWN_TOOL,
      connection_id: "e2e-shown",
      path: "/owner",
      description: "Who owns a path of the repo.",
      input_schema: {
        type: "object",
        properties: { path: { type: "string", description: "A path in the repo." } },
        required: ["path"],
        additionalProperties: false,
      },
      writes: false,
      reads_private: true,
      reads_untrusted: false,
      sends_out: false,
    },
  });
  expect([201, 409], await created.text()).toContain(created.status());
  if (created.status() === 201) {
    const published = await request.post(`${apiURL}/tools/${SHOWN_TOOL}/publish`, {
      params,
      data: { version: 1 },
    });
    expect(published.status(), await published.text()).toBe(200);
  }
  return SHOWN_TOOL;
}

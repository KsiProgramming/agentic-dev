import { expect, type APIRequestContext, type Page } from "@playwright/test";

import { ensureShownMcp } from "./explorer-mock";
import { createWorkflow } from "./workflows";
import { apiURL, e2eWorkspaceId } from "./workspace";

/** A published team prompt, and a workflow with a node that takes it and a resource grant, for
 * the screens that only show them (a11y, layout). The server is never reached. */
export const SHOWN_PROMPT = "e2e-shown-prompt";

const LONG = "a_rather_long_name_for_an_argument_that_has_to_wrap_somewhere";

export async function ensureShownPrompt(request: APIRequestContext) {
  const connection = await ensureShownMcp(request);
  const params = { workspace_id: e2eWorkspaceId() };
  const created = await request.post(`${apiURL}/prompts`, {
    params,
    data: {
      id: SHOWN_PROMPT,
      description: "How the team reviews one area.",
      text: `Review {{area}} with care.\n\n{{${LONG}}}`,
      arguments: [{ name: "area", required: true }, { name: LONG }],
      source: { connection, prompt: "review_change", captured_at: new Date().toISOString() },
    },
  });
  expect([201, 409], await created.text()).toContain(created.status());
  if (created.status() === 201) {
    const published = await request.post(`${apiURL}/prompts/${SHOWN_PROMPT}/publish`, {
      params,
      data: { version: 1 },
    });
    expect(published.status(), await published.text()).toBe(200);
  }
  return { prompt: SHOWN_PROMPT, connection };
}

export async function shownWorkflow(request: APIRequestContext, label: string): Promise<string> {
  const { prompt, connection } = await ensureShownPrompt(request);
  const id = `e2e-${label}-mcp-${Date.now()}`;
  await createWorkflow(request, {
    spec_version: "0",
    id,
    name: "E2E MCP screens",
    root: {
      type: "sequence",
      id: "main",
      steps: [
        {
          type: "agent",
          id: "writer",
          role: "Writer",
          instructions_from: { prompt, version: 1, arguments: { area: "docs" } },
          resources: [{ connection, uri_template: "team://handbook/{a_long_page_name}" }],
        },
      ],
    },
  });
  return id;
}

/** Answers "Capture again" in the browser: the shown connection's server does not exist. */
export async function mockCapture(page: Page, connection: string) {
  await page.route(
    (url) => url.pathname === `/tool-connections/${connection}/prompt-captures`,
    (route) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: {
          prompt: "review_change",
          description: "Review a change.",
          text: `Review {{area}} with care.\n\n{{${LONG}}}`,
          arguments: [
            { name: "area", description: null, required: true, status: "placed" },
            { name: LONG, description: "A long one.", required: false, status: "not_found" },
          ],
          omitted: [{ type: "image", role: "user", uri: null, mime_type: "image/png" }],
          refusal: null,
          captured_at: "2026-12-24T10:00:00Z",
        },
      }),
  );
}

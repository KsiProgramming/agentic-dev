import type { APIRequestContext, Page, Route } from "@playwright/test";
import { expect } from "@playwright/test";

import { apiURL, e2eWorkspaceId } from "./workspace";

/** For the screens that only show the MCP explorer (a11y, layout): a real MCP connection whose
 * server is never reached, and the session's routes answered by the page's own routes, so no
 * server is needed. `explorer.spec.ts` runs the real thing. */
export const SHOWN_MCP = "e2e-shown-mcp";

export async function ensureShownMcp(request: APIRequestContext): Promise<string> {
  const created = await request.post(`${apiURL}/tool-connections`, {
    params: { workspace_id: e2eWorkspaceId() },
    data: {
      connection_id: SHOWN_MCP,
      name: "E2E shown MCP",
      kind: "mcp",
      base_url: "https://mcp.e2e.example/mcp",
      auth: "none",
    },
  });
  expect([201, 409], await created.text()).toContain(created.status());
  return SHOWN_MCP;
}

const LONG = "a_rather_long_name_for_a_tool_that_has_to_wrap_or_be_cut_somewhere";

const TOOLS = [
  {
    name: "lookup_owner",
    description: "Who owns a path of the repo.",
    input_schema: {
      type: "object",
      properties: { path: { type: "string", description: "A path in the repo." } },
      required: ["path"],
    },
    annotations: { readOnlyHint: true },
  },
  {
    name: "review_plan",
    description: "A plan for some files.",
    input_schema: {
      type: "object",
      required: ["files"],
      properties: {
        files: {
          type: "array",
          items: {
            type: "object",
            required: ["path"],
            properties: {
              path: { type: "string", maxLength: 100 },
              lines: { type: "integer", description: "Lines changed." },
            },
          },
        },
        due: { type: "string", format: "date" },
      },
    },
    annotations: { readOnlyHint: true },
  },
  { name: LONG, description: "Posts a note.", input_schema: { type: "object", properties: {} } },
];

const at = "2026-12-22T12:00:00Z";

const frames = [
  `event: stream\ndata: ${JSON.stringify({ open: true })}`,
  ...["server/discover", "tools/list"].map(
    (method, i) =>
      `event: exchange\nid: ${i + 1}\ndata: ${JSON.stringify({
        seq: i + 1,
        direction: "client",
        kind: "request",
        method,
        status: "ok",
        error_code: null,
        ms: 12 + i,
        request_bytes: 80,
        response_bytes: 420,
        at,
        dropped: 0,
      })}`,
  ),
  `event: notification\nid: 3\ndata: ${JSON.stringify({
    seq: 3,
    direction: "server",
    kind: "notification",
    method: "notifications/message",
    status: "ok",
    error_code: null,
    ms: null,
    request_bytes: 90,
    response_bytes: 0,
    at,
    dropped: 0,
    message: { method: "notifications/message", params: { level: "info", data: LONG.repeat(3) } },
    message_cut: false,
  })}`,
];

/** An answer with Markdown, a table with a nested value, a long path and another alphabet. */
const ANSWER = {
  ok: true,
  status: null,
  code: null,
  ms: 41,
  bytes_in: 640,
  bytes_out: 120,
  text: `## Plan\n\nTwo steps for **Zürich** and 東京:\n\n- read\n- review\n\n\`${LONG}\``,
  data: {
    due: "2026-12-31",
    steps: [
      { path: `docs/${LONG}.md`, owner: "team-docs", minutes: 8, checks: ["links", "style"] },
      { path: "api/b.py", owner: "team-platform", minutes: 2, checks: [] },
    ],
  },
  input_valid: true,
  input_problem: null,
  output_checked: false,
  output_valid: null,
  output_problem: null,
};

const ROUTES: Record<string, unknown> = {
  "POST /shown/call-tool": ANSWER,
  "POST ": {
    session_id: "shown",
    name: "team",
    title: "Team service",
    version: "1.0.0",
    instructions: "Ask who owns a path before changing it.",
    protocol_version: "2026-07-28",
    capabilities: {
      tools: true,
      resources: true,
      prompts: false,
      logging: true,
      completions: false,
    },
    notification_stream: true,
    expires_at: "2026-12-22T12:30:00Z",
  },
  "GET /shown/tools": { items: TOOLS },
  "GET /shown/resources": {
    items: [{ uri: `team://${LONG}`, name: "handbook", mime_type: "text/markdown" }],
  },
  "GET /shown/resource-templates": { items: [] },
  "GET /shown/exchanges/2": {
    seq: 2,
    direction: "client",
    kind: "request",
    method: "tools/list",
    status: "ok",
    error_code: null,
    ms: 13,
    request_bytes: 80,
    response_bytes: 420,
    at,
    request: { jsonrpc: "2.0", id: 2, method: "tools/list" },
    request_cut: false,
    response: { jsonrpc: "2.0", id: 2, result: { tools: TOOLS } },
    response_cut: false,
  },
};

export async function mockExplorer(page: Page, connectionId = SHOWN_MCP) {
  const origin = new URL(apiURL).origin;
  const base = `/tool-connections/${connectionId}/explorer-sessions`;
  const cors = (route: Route) => ({
    "access-control-allow-origin": route.request().headers()["origin"] ?? "*",
    "access-control-allow-credentials": "true",
    "access-control-allow-methods": "GET, POST, DELETE",
    "access-control-allow-headers": "content-type",
  });
  await page.route(
    (url) => url.origin === origin && url.pathname.startsWith(base),
    async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.slice(base.length);
      if (request.method() === "OPTIONS" || request.method() === "DELETE") {
        return route.fulfill({ status: 204, headers: cors(route) });
      }
      if (path === "/shown/events") {
        // The body ends at once; `retry` keeps the browser from asking again during the test.
        return route.fulfill({
          status: 200,
          contentType: "text/event-stream",
          body: `retry: 600000\n\n${frames.join("\n\n")}\n\n`,
          headers: cors(route),
        });
      }
      const body = ROUTES[`${request.method()} ${path}`];
      return route.fulfill({
        status: body === undefined ? 404 : request.method() === "POST" ? 201 : 200,
        json: body ?? { detail: "not mocked" },
        headers: cors(route),
      });
    },
  );
}

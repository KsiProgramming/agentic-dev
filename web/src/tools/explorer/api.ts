import { createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

/** The explorer's session on an MCP server (15.8). What the server says is data. */
export type ExplorerSessionInfo = components["schemas"]["ExplorerSessionResponse"];
export type ExplorerTool = components["schemas"]["ExplorerTool"];
export type ExplorerResource = components["schemas"]["ExplorerResource"];
export type ExplorerTemplate = components["schemas"]["ExplorerTemplate"];
export type ExplorerPrompt = components["schemas"]["ExplorerPrompt"];
export type ResourceContent = components["schemas"]["ResourceContent"];
export type PromptMessage = components["schemas"]["PromptMessageOut"];
export type PingResult = components["schemas"]["PingResult"];
export type ExchangeFrame = components["schemas"]["ExplorerExchangeFrame"];
export type NotificationFrame = components["schemas"]["ExplorerNotificationFrame"];
export type ExchangeDetail = components["schemas"]["ExchangeDetail"];

/** Where one session's requests go. */
export interface SessionRef {
  workspaceId: string;
  connectionId: string;
  sessionId: string;
  baseUrl: string;
}

export const sessionUrl = (s: SessionRef, path: string) =>
  `${s.baseUrl}/tool-connections/${encodeURIComponent(s.connectionId)}/explorer-sessions/${encodeURIComponent(s.sessionId)}${path}?workspace_id=${encodeURIComponent(s.workspaceId)}`;

const params = (s: SessionRef) => ({
  path: { connection_id: s.connectionId, session_id: s.sessionId },
  query: { workspace_id: s.workspaceId },
});

/** The answer, or the refusal as an `ApiError` carrying its `.code`. */
export async function answer<T>(
  request: () => Promise<{ data?: T; error?: unknown; response: Response }>,
  fallback: string,
): Promise<T> {
  let result;
  try {
    result = await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
  if (result.data === undefined) throw new ApiError(result.response.status, result.error, fallback);
  return result.data;
}

export const openSession = (workspaceId: string, connectionId: string, baseUrl: string) =>
  answer(
    () =>
      createApiClient(baseUrl).POST("/tool-connections/{connection_id}/explorer-sessions", {
        params: { path: { connection_id: connectionId }, query: { workspace_id: workspaceId } },
      }),
    "Could not connect to the server",
  );

/** Closes a session, also while the page is being left (`keepalive`). Nobody waits for it: the
 * API closes an abandoned session after a minute anyway. */
export function closeSession(s: SessionRef): void {
  const request = new Request(sessionUrl(s, ""), { method: "DELETE", keepalive: true });
  void fetch(request).catch(() => undefined);
}

export const listTools = async (s: SessionRef) =>
  (
    await answer(
      () =>
        createApiClient(s.baseUrl).GET(
          "/tool-connections/{connection_id}/explorer-sessions/{session_id}/tools",
          { params: params(s) },
        ),
      "Could not list the tools",
    )
  ).items;

export const listResources = async (s: SessionRef) =>
  (
    await answer(
      () =>
        createApiClient(s.baseUrl).GET(
          "/tool-connections/{connection_id}/explorer-sessions/{session_id}/resources",
          { params: params(s) },
        ),
      "Could not list the resources",
    )
  ).items;

export const listTemplates = async (s: SessionRef) =>
  (
    await answer(
      () =>
        createApiClient(s.baseUrl).GET(
          "/tool-connections/{connection_id}/explorer-sessions/{session_id}/resource-templates",
          { params: params(s) },
        ),
      "Could not list the resource templates",
    )
  ).items;

export const listPrompts = async (s: SessionRef) =>
  (
    await answer(
      () =>
        createApiClient(s.baseUrl).GET(
          "/tool-connections/{connection_id}/explorer-sessions/{session_id}/prompts",
          { params: params(s) },
        ),
      "Could not list the prompts",
    )
  ).items;

export const readResource = (
  s: SessionRef,
  body: { uri: string } | { uri_template: string; values: Record<string, string> },
) =>
  answer(
    () =>
      createApiClient(s.baseUrl).POST(
        "/tool-connections/{connection_id}/explorer-sessions/{session_id}/read-resource",
        { params: params(s), body: body as never },
      ),
    "Could not read the resource",
  );

export const getPrompt = (s: SessionRef, name: string, args: Record<string, string>) =>
  answer(
    () =>
      createApiClient(s.baseUrl).POST(
        "/tool-connections/{connection_id}/explorer-sessions/{session_id}/get-prompt",
        { params: params(s), body: { name, arguments: args } },
      ),
    "Could not render the prompt",
  );

export const callTool = (
  s: SessionRef,
  name: string,
  args: Record<string, unknown>,
  confirm: boolean,
) =>
  answer(
    () =>
      createApiClient(s.baseUrl).POST(
        "/tool-connections/{connection_id}/explorer-sessions/{session_id}/call-tool",
        { params: params(s), body: { name, arguments: args as never, confirm } },
      ),
    "Could not call the tool",
  );

export const pingSession = (s: SessionRef) =>
  answer(
    () =>
      createApiClient(s.baseUrl).POST(
        "/tool-connections/{connection_id}/explorer-sessions/{session_id}/ping",
        { params: params(s) },
      ),
    "Could not ping the server",
  );

export const getExchange = (s: SessionRef, seq: number) =>
  answer(
    () =>
      createApiClient(s.baseUrl).GET(
        "/tool-connections/{connection_id}/explorer-sessions/{session_id}/exchanges/{seq}",
        { params: { ...params(s), path: { ...params(s).path, seq } } },
      ),
    "Could not load this exchange",
  );

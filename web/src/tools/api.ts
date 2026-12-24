"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";
import { definitionsKey } from "@/definitions/api";
import { nodeTypesKey } from "@/workflows/node-types";

/** The workspace's own tools (15.4, shown in 15.7): connections, tools, versions, the test call. */
export type ToolConnection = components["schemas"]["ToolConnectionResponse"];
export type ToolSummary = components["schemas"]["ToolSummaryOut"];
export type ToolVersion = components["schemas"]["ToolVersionResponse"];
export type RemoteTool = components["schemas"]["RemoteToolOut"];
export type TestResult = components["schemas"]["TestToolResponse"];
export type NewConnection = components["schemas"]["CreateConnectionRequest"];
/** The definition of a version: what "New tool" and "New version" send. */
export type ToolDefinition = components["schemas"]["ToolVersionRequest"];

const root = (workspaceId: string) => ["workspace", workspaceId, "tools"] as const;
export const connectionsKey = (workspaceId: string) =>
  [...root(workspaceId), "connections"] as const;
export const toolListKey = (workspaceId: string) => [...root(workspaceId), "list"] as const;
export const toolVersionsKey = (workspaceId: string, toolId: string) =>
  [...root(workspaceId), "tool", toolId, "versions"] as const;
export const toolVersionKey = (workspaceId: string, toolId: string, version: number) =>
  [...root(workspaceId), "tool", toolId, "version", version] as const;
const remoteToolsKey = (workspaceId: string, connectionId: string) =>
  [...root(workspaceId), "remote", connectionId] as const;

async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

/** The answer, or the refusal as an `ApiError` carrying its body (`.code`, for the form). */
function answer<T>(result: { data?: T; error?: unknown; response: Response }, fallback: string): T {
  if (result.data === undefined) throw new ApiError(result.response.status, result.error, fallback);
  return result.data;
}

export function useToolConnections(workspaceId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: connectionsKey(workspaceId),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/tool-connections", {
            params: { query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the connections",
      ).items,
  });
}

export function useTools(workspaceId: string, baseUrl = apiBaseUrl(), enabled = true) {
  return useQuery({
    queryKey: toolListKey(workspaceId),
    enabled,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/tools", {
            params: { query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the tools",
      ).items,
  });
}

/** Every version of a tool, newest first; `null` data is never returned: a missing tool is a
 * `404` error (`ApiError.status`). */
export function useToolVersions(workspaceId: string, toolId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: toolVersionsKey(workspaceId, toolId),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/tools/{tool_id}/versions", {
            params: { path: { tool_id: toolId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the tool",
      ).items,
    retry: (count, err) => !(err instanceof ApiError && err.status === 404) && count < 2,
  });
}

/** One version of a tool (a version never changes, so it is never refetched). */
export function useToolVersion(
  workspaceId: string,
  toolId: string,
  version: number | null,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: toolVersionKey(workspaceId, toolId, version ?? 0),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/tools/{tool_id}", {
            params: {
              path: { tool_id: toolId },
              query: { workspace_id: workspaceId, version: version ?? undefined },
            },
          }),
        ),
        "Could not load the version",
      ),
    enabled: version !== null,
    staleTime: Infinity,
  });
}

/** The tools an MCP connection's server lists; nothing is asked until `enabled`. A refusal is an
 * `ApiError` whose `.code` is fixed (`address_refused`, `connect_failed`, ...). */
export function useRemoteTools(
  workspaceId: string,
  connectionId: string | null,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: remoteToolsKey(workspaceId, connectionId ?? ""),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/tool-connections/{connection_id}/remote-tools", {
            params: {
              path: { connection_id: connectionId ?? "" },
              query: { workspace_id: workspaceId },
            },
          }),
        ),
        "Could not list the server's tools",
      ).items,
    enabled: connectionId !== null,
    retry: false,
    staleTime: 0,
  });
}

/** `POST /tool-connections`: the secret goes up once and is never read back. */
export function useCreateConnection(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: NewConnection) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/tool-connections", {
            params: { query: { workspace_id: workspaceId } },
            body,
          }),
        ),
        "Could not add the connection",
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: connectionsKey(workspaceId) }),
  });
}

/** `PUT /tool-connections/{id}/secret`: only the new secret is sent. */
export function useSetConnectionSecret(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ connectionId, secret }: { connectionId: string; secret: string }) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).PUT("/tool-connections/{connection_id}/secret", {
            params: { path: { connection_id: connectionId }, query: { workspace_id: workspaceId } },
            body: { secret },
          }),
        ),
        "Could not replace the secret",
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: connectionsKey(workspaceId) }),
  });
}

function useRefresh(workspaceId: string) {
  const queryClient = useQueryClient();
  return async (toolId: string) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: toolListKey(workspaceId) }),
      queryClient.invalidateQueries({ queryKey: toolVersionsKey(workspaceId, toolId) }),
      // A published tool joins the palette and the side panel's picker.
      queryClient.invalidateQueries({ queryKey: nodeTypesKey(workspaceId) }),
    ]);
  };
}

/** `POST /tools`: a new tool as a draft, version 1. */
export function useCreateTool(workspaceId: string, baseUrl = apiBaseUrl()) {
  const refresh = useRefresh(workspaceId);
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      toolId,
      definition,
      fromDraft,
    }: {
      toolId: string;
      definition: ToolDefinition;
      /** The draft this tool was drafted in (15.5): marked saved by the same request. */
      fromDraft?: components["schemas"]["FromDraftIn"];
    }) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/tools", {
            params: { query: { workspace_id: workspaceId } },
            body: { ...definition, tool_id: toolId, from_draft: fromDraft },
          }),
        ),
        "Could not create the tool",
      ),
    onSuccess: async (version, { fromDraft }) => {
      if (fromDraft) {
        await queryClient.invalidateQueries({ queryKey: definitionsKey(workspaceId) });
      }
      await refresh(version.tool_id);
    },
  });
}

/** `POST /tools/{id}/versions`: the next version, a draft. */
export function useAddToolVersion(workspaceId: string, toolId: string, baseUrl = apiBaseUrl()) {
  const refresh = useRefresh(workspaceId);
  return useMutation({
    mutationFn: async (definition: ToolDefinition) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/tools/{tool_id}/versions", {
            params: { path: { tool_id: toolId }, query: { workspace_id: workspaceId } },
            body: definition,
          }),
        ),
        "Could not save the version",
      ),
    onSuccess: () => refresh(toolId),
  });
}

/** `POST /tools/{id}/publish`. */
export function usePublishTool(workspaceId: string, toolId: string, baseUrl = apiBaseUrl()) {
  const refresh = useRefresh(workspaceId);
  return useMutation({
    mutationFn: async (version: number) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/tools/{tool_id}/publish", {
            params: { path: { tool_id: toolId }, query: { workspace_id: workspaceId } },
            body: { version },
          }),
        ),
        "Could not publish the version",
      ),
    onSuccess: () => refresh(toolId),
  });
}

/** `POST /tools/{id}/versions/{v}/test`: calls the endpoint for real. `write` confirms a tool
 * that writes. A failed call is still an answer (`ok: false`, with its `code`). */
export function useTestToolVersion(workspaceId: string, toolId: string, baseUrl = apiBaseUrl()) {
  return useMutation({
    mutationFn: async ({
      version,
      args,
      write,
    }: {
      version: number;
      args: Record<string, unknown>;
      write: boolean;
    }): Promise<TestResult> =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/tools/{tool_id}/versions/{version}/test", {
            params: {
              path: { tool_id: toolId, version },
              query: { workspace_id: workspaceId },
            },
            body: { arguments: args as never, write },
          }),
        ),
        "Could not test the tool",
      ),
  });
}

"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

/** Team prompts (15.9): captured from an MCP server, reviewed, versioned and published. */
export type PromptSummary = components["schemas"]["PromptSummaryOut"];
export type PromptDetail = components["schemas"]["PromptResponse"];
export type PromptVersion = components["schemas"]["PromptVersionResponse"];
export type PromptArgument = PromptVersion["arguments"][number];
export type PromptCapture = components["schemas"]["PromptCaptureResponse"];
export type PromptCreate = components["schemas"]["CreatePromptRequest"];
export type PromptVersionCreate = components["schemas"]["PromptContentIn"];
export type PromptUse = components["schemas"]["PromptUseOut"];

const root = (workspaceId: string) => ["workspace", workspaceId, "prompts"] as const;
export const promptListKey = (workspaceId: string) => [...root(workspaceId), "list"] as const;
export const promptKey = (workspaceId: string, promptId: string) =>
  [...root(workspaceId), "prompt", promptId] as const;
export const promptVersionsKey = (workspaceId: string, promptId: string) =>
  [...promptKey(workspaceId, promptId), "versions"] as const;
export const promptUsesKey = (workspaceId: string, promptId: string) =>
  [...promptKey(workspaceId, promptId), "uses"] as const;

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

const missing = (count: number, err: Error) =>
  !(err instanceof ApiError && err.status === 404) && count < 2;

export function usePrompts(workspaceId: string, baseUrl = apiBaseUrl(), enabled = true) {
  return useQuery({
    queryKey: promptListKey(workspaceId),
    enabled,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/prompts", {
            params: { query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the team prompts",
      ).items,
  });
}

/** One prompt with its latest and its published version. A missing one is a `404` `ApiError`. */
export function usePrompt(
  workspaceId: string,
  promptId: string,
  baseUrl = apiBaseUrl(),
  enabled = true,
) {
  return useQuery({
    queryKey: promptKey(workspaceId, promptId),
    enabled,
    retry: missing,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/prompts/{prompt_id}", {
            params: { path: { prompt_id: promptId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the prompt",
      ),
  });
}

/** Every version of a prompt, newest first. */
export function usePromptVersions(
  workspaceId: string,
  promptId: string,
  baseUrl = apiBaseUrl(),
  enabled = true,
) {
  return useQuery({
    queryKey: promptVersionsKey(workspaceId, promptId),
    enabled,
    retry: missing,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/prompts/{prompt_id}/versions", {
            params: { path: { prompt_id: promptId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the prompt",
      ).items,
  });
}

export function usePromptUses(workspaceId: string, promptId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: promptUsesKey(workspaceId, promptId),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/prompts/{prompt_id}/used-by", {
            params: { path: { prompt_id: promptId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load where the prompt is used",
      ).items,
  });
}

/** Render a server's prompt with markers and return the text to review. Saves nothing. A
 * query, not a mutation, though it is a `POST`: it is asked for as the capture sheet opens.
 * `attempt` asks again with the same samples. */
export function usePromptCapture(
  workspaceId: string,
  input: {
    connectionId: string;
    prompt: string;
    samples: Record<string, string>;
    attempt: number;
  },
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [
      "workspace",
      workspaceId,
      "prompt-capture",
      input.connectionId,
      input.prompt,
      input.samples,
      input.attempt,
    ],
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/tool-connections/{connection_id}/prompt-captures", {
            params: {
              path: { connection_id: input.connectionId },
              query: { workspace_id: workspaceId },
            },
            body: { prompt: input.prompt, samples: input.samples },
          }),
        ),
        "Could not capture the prompt",
      ),
  });
}

function useInvalidate(workspaceId: string) {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: root(workspaceId) });
}

export function useCreatePrompt(workspaceId: string, baseUrl = apiBaseUrl()) {
  const invalidate = useInvalidate(workspaceId);
  return useMutation({
    mutationFn: async (body: PromptCreate) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/prompts", {
            params: { query: { workspace_id: workspaceId } },
            body,
          }),
        ),
        "Could not save the prompt",
      ),
    onSuccess: invalidate,
  });
}

export function useAddPromptVersion(workspaceId: string, baseUrl = apiBaseUrl()) {
  const invalidate = useInvalidate(workspaceId);
  return useMutation({
    mutationFn: async ({ promptId, body }: { promptId: string; body: PromptVersionCreate }) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/prompts/{prompt_id}/versions", {
            params: { path: { prompt_id: promptId }, query: { workspace_id: workspaceId } },
            body,
          }),
        ),
        "Could not save the version",
      ),
    onSuccess: invalidate,
  });
}

export function usePublishPrompt(workspaceId: string, baseUrl = apiBaseUrl()) {
  const invalidate = useInvalidate(workspaceId);
  return useMutation({
    mutationFn: async ({ promptId, version }: { promptId: string; version: number }) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/prompts/{prompt_id}/publish", {
            params: { path: { prompt_id: promptId }, query: { workspace_id: workspaceId } },
            body: { version },
          }),
        ),
        "Could not publish the prompt",
      ),
    onSuccess: invalidate,
  });
}

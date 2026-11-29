"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

/** A draft of the Architect (9.4): a goal, drafted in the background, read back as it runs. */
export type Draft = components["schemas"]["DraftView"];
export type DraftRow = components["schemas"]["DraftRow"];
export type DraftEvent = components["schemas"]["DraftEventOut"];
/** A goal to draft for. `mode` is always `assisted` for now, so it is left out. */
export type DraftCreate = Omit<components["schemas"]["DraftCreate"], "mode">;
export type DraftStatus = Draft["status"];

/** How often a queued or running draft is read again. */
export const DRAFT_POLL_MS = 2000;

export function draftKey(workspaceId: string, draftId: string) {
  return ["workspace", workspaceId, "architect-draft", draftId] as const;
}

function draftEventsKey(workspaceId: string, draftId: string) {
  return [...draftKey(workspaceId, draftId), "events"] as const;
}

export function draftsKey(workspaceId: string) {
  return ["workspace", workspaceId, "architect-drafts"] as const;
}

/** Whether a worker still has the draft to do. */
export function isLive(status: DraftStatus | undefined): boolean {
  return status === "queued" || status === "running";
}

/** Fetch errors become "Could not reach the API." instead of the browser's TypeError. */
async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

/** `POST /architect/drafts`: queues a draft. A refusal is an `ApiError` carrying the API's
 * `code` (`goal_too_long`, `workflow_not_found`, `copilot_connection_required`, …). */
export function useCreateDraft(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: DraftCreate) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/architect/drafts", {
          params: { query: { workspace_id: workspaceId } },
          body: { ...body, mode: "assisted" },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not ask for the draft");
      return data;
    },
    onSuccess: (draft) => {
      queryClient.setQueryData(draftKey(workspaceId, draft.id), draft);
      void queryClient.invalidateQueries({ queryKey: draftsKey(workspaceId) });
    },
  });
}

/** `GET /architect/drafts/{id}`, read again every `DRAFT_POLL_MS` while it is queued or running.
 * `null` when there is no such draft in the workspace. */
export function useDraft(workspaceId: string, draftId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: draftKey(workspaceId, draftId),
    queryFn: async (): Promise<Draft | null> => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/architect/drafts/{draft_id}", {
          params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
        }),
      );
      if (response.status === 404) return null;
      if (!data) throw new ApiError(response.status, error, "Could not load the draft");
      return data;
    },
    refetchInterval: (query) => (isLive(query.state.data?.status) ? DRAFT_POLL_MS : false),
  });
}

/** `GET /architect/drafts/{id}/events`: the agent's calls and messages, in order, read again with
 * the draft while it is live (and once more when it finishes). */
export function useDraftEvents(
  workspaceId: string,
  draftId: string,
  status: DraftStatus | undefined,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [...draftEventsKey(workspaceId, draftId), status ?? "unknown"],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/architect/drafts/{draft_id}/events", {
          params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the activity");
      return data.items;
    },
    enabled: status !== undefined,
    refetchInterval: isLive(status) ? DRAFT_POLL_MS : false,
  });
}

/** `GET /architect/drafts`: the workspace's drafts, newest first (the first page). */
export function useDrafts(workspaceId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: draftsKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/architect/drafts", {
          params: { query: { workspace_id: workspaceId, limit: 25 } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the drafts");
      return data.items;
    },
    refetchInterval: (query) =>
      query.state.data?.some((d) => isLive(d.status)) ? DRAFT_POLL_MS * 2 : false,
  });
}

/** `POST /architect/drafts/{id}/cancel`. */
export function useCancelDraft(workspaceId: string, draftId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).POST("/architect/drafts/{draft_id}/cancel", {
          params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
        }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not cancel the draft");
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: draftKey(workspaceId, draftId) });
      void queryClient.invalidateQueries({ queryKey: draftsKey(workspaceId) });
    },
  });
}

/** `POST /architect/drafts/{id}/accept`: makes a valid draft a workflow. A refusal is an
 * `ApiError`: `draft_no_longer_valid`, `version_conflict`, `workflow_exists`, … */
export function useAcceptDraft(workspaceId: string, draftId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (name?: string) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/architect/drafts/{draft_id}/accept", {
          params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
          body: name ? { name } : {},
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not create the workflow");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: draftKey(workspaceId, draftId) });
      void queryClient.invalidateQueries({ queryKey: draftsKey(workspaceId) });
      void queryClient.invalidateQueries({ queryKey: ["workspace", workspaceId, "workflows"] });
    },
  });
}

"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

/** Definitions drafted from a Markdown file (15.5): tools, a skill or a template's publishing
 * details. Nothing here creates any of them: a person saves a draft through the usual forms. */
export type Definition = components["schemas"]["DefinitionView"];
export type DefinitionSummary = components["schemas"]["DefinitionSummary"];
export type DefinitionCreate = components["schemas"]["DefinitionCreate"];
export type DefinitionKind = Definition["kind"];
export type DefinitionStatus = Definition["status"];
export type DefinitionEvent = components["schemas"]["DefinitionEvent"];
export type DraftedTool = components["schemas"]["DraftedToolOut"];
export type DraftedSkill = components["schemas"]["DraftedSkill"];
export type DraftedTemplate = components["schemas"]["DraftedTemplate"];
export type SaidAbout = components["schemas"]["SaidAboutOut"];
export type NotDrafted = components["schemas"]["NotDrafted"];
export type FromDraft = components["schemas"]["FromDraftIn"];

/** How often a queued or running draft is read again. */
export const DEFINITION_POLL_MS = 2000;

export const definitionsKey = (workspaceId: string) =>
  ["workspace", workspaceId, "definition-drafts"] as const;
export const definitionKey = (workspaceId: string, draftId: string) =>
  [...definitionsKey(workspaceId), "draft", draftId] as const;

/** Whether a worker still has the draft to do. */
export function isLive(status: DefinitionStatus | undefined): boolean {
  return status === "queued" || status === "running";
}

async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

function answer<T>(result: { data?: T; error?: unknown; response: Response }, fallback: string): T {
  if (result.data === undefined) throw new ApiError(result.response.status, result.error, fallback);
  return result.data;
}

/** `POST /definition-drafts`: stores the file, redacted, and queues the draft. */
export function useCreateDefinition(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: DefinitionCreate) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/definition-drafts", {
            params: { query: { workspace_id: workspaceId } },
            body,
          }),
        ),
        "Could not ask for the draft",
      ),
    onSuccess: (draft) => {
      queryClient.setQueryData(definitionKey(workspaceId, draft.id), draft);
      void queryClient.invalidateQueries({ queryKey: definitionsKey(workspaceId) });
    },
  });
}

/** `GET /definition-drafts/{id}`, read again while it is queued or running; `null` when the
 * workspace has no such draft. */
export function useDefinition(workspaceId: string, draftId: string | null, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: definitionKey(workspaceId, draftId ?? ""),
    enabled: draftId !== null,
    queryFn: async (): Promise<Definition | null> => {
      const result = await call(() =>
        createApiClient(baseUrl).GET("/definition-drafts/{draft_id}", {
          params: { path: { draft_id: draftId ?? "" }, query: { workspace_id: workspaceId } },
        }),
      );
      if (result.response.status === 404) return null;
      return answer(result, "Could not load the draft");
    },
    refetchInterval: (query) => (isLive(query.state.data?.status) ? DEFINITION_POLL_MS : false),
  });
}

/** The newest drafts of one kind. */
export function useDefinitions(
  workspaceId: string,
  kind: DefinitionKind,
  limit = 5,
  baseUrl = apiBaseUrl(),
  enabled = true,
) {
  return useQuery({
    enabled,
    queryKey: [...definitionsKey(workspaceId), "list", kind, limit],
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/definition-drafts", {
            params: { query: { workspace_id: workspaceId, kind, limit } },
          }),
        ),
        "Could not load the drafts",
      ).items,
    refetchInterval: (query) =>
      query.state.data?.some((d) => isLive(d.status)) ? DEFINITION_POLL_MS : false,
  });
}

/** The redacted text of a draft's file, which never changes. */
export function useDefinitionFile(
  workspaceId: string,
  draftId: string,
  enabled = true,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [...definitionKey(workspaceId, draftId), "file"],
    enabled,
    staleTime: Infinity,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/definition-drafts/{draft_id}/file", {
            params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the file",
      ),
  });
}

/** What the drafting agent did, in order; read again while the draft is live, and once more
 * when it ends (the status is part of the key). */
export function useDefinitionEvents(
  workspaceId: string,
  draftId: string,
  status: DefinitionStatus | undefined,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [...definitionKey(workspaceId, draftId), "events", status ?? ""],
    enabled: status !== undefined,
    placeholderData: keepPreviousData,
    refetchInterval: isLive(status) ? DEFINITION_POLL_MS : false,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/definition-drafts/{draft_id}/events", {
            params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the activity",
      ).items,
  });
}

/** `POST /definition-drafts/{id}/cancel`. */
export function useCancelDefinition(workspaceId: string, draftId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/definition-drafts/{draft_id}/cancel", {
            params: { path: { draft_id: draftId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not cancel the draft",
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: definitionsKey(workspaceId) }),
  });
}

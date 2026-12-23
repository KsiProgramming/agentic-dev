"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";
import { definitionsKey } from "@/definitions/api";

/** The workspace's skills (15.3, shown in 15.6): versions, files, publishing and use. */
export type SkillSummary = components["schemas"]["SkillSummaryOut"];
export type SkillVersion = components["schemas"]["SkillVersionResponse"];
export type SkillImport = components["schemas"]["ImportSkillRequest"];
export type SkillUse = components["schemas"]["SkillUseOut"];

const root = (workspaceId: string) => ["workspace", workspaceId, "skills"] as const;
export const skillListKey = (workspaceId: string) => [...root(workspaceId), "list"] as const;
const skillKey = (workspaceId: string, skillId: string) =>
  [...root(workspaceId), "skill", skillId] as const;
export const skillVersionsKey = (workspaceId: string, skillId: string) =>
  [...skillKey(workspaceId, skillId), "versions"] as const;
export const skillVersionKey = (workspaceId: string, skillId: string, version: number) =>
  [...skillKey(workspaceId, skillId), "version", version] as const;
const skillFileKey = (workspaceId: string, skillId: string, version: number, path: string) =>
  [...skillKey(workspaceId, skillId), "file", version, path] as const;
export const skillUsesKey = (workspaceId: string, skillId: string) =>
  [...skillKey(workspaceId, skillId), "uses"] as const;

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

export function useSkills(workspaceId: string, baseUrl = apiBaseUrl(), enabled = true) {
  return useQuery({
    queryKey: skillListKey(workspaceId),
    enabled,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/skills", {
            params: { query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the skills",
      ).items,
  });
}

const missing = (count: number, err: Error) =>
  !(err instanceof ApiError && err.status === 404) && count < 2;

/** Every version of a skill, newest first. A skill the workspace lacks is a `404` `ApiError`. */
export function useSkillVersions(
  workspaceId: string,
  skillId: string,
  baseUrl = apiBaseUrl(),
  enabled = true,
) {
  return useQuery({
    queryKey: skillVersionsKey(workspaceId, skillId),
    enabled,
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/skills/{skill_id}/versions", {
            params: { path: { skill_id: skillId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the skill",
      ).items,
    retry: missing,
  });
}

function versionQuery(workspaceId: string, skillId: string, version: number, baseUrl: string) {
  return {
    queryKey: skillVersionKey(workspaceId, skillId, version),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/skills/{skill_id}", {
            params: {
              path: { skill_id: skillId },
              query: { workspace_id: workspaceId, version },
            },
          }),
        ),
        "Could not load the skill's version",
      ),
    retry: missing,
    // A version never changes; only when it was published can, which the lists refresh.
    staleTime: Infinity,
  };
}

/** The versions named by `refs` (a skill and a version each), for pins that are not the latest
 * published one. */
export function usePinnedSkillVersions(
  workspaceId: string,
  refs: readonly { id: string; version: number }[],
  baseUrl = apiBaseUrl(),
) {
  return useQueries({
    queries: refs.map((ref) => versionQuery(workspaceId, ref.id, ref.version, baseUrl)),
  });
}

/** The text of one file of a version, as plain text. */
function fileQuery(
  workspaceId: string,
  skillId: string,
  version: number,
  path: string,
  baseUrl: string,
) {
  return {
    queryKey: skillFileKey(workspaceId, skillId, version, path),
    queryFn: async () => {
      const result = await call(() =>
        createApiClient(baseUrl).GET("/skills/{skill_id}/files/{path}", {
          params: {
            path: { skill_id: skillId, path },
            query: { workspace_id: workspaceId, version },
          },
          parseAs: "arrayBuffer",
        }),
      );
      if (!result.response.ok) {
        throw new ApiError(result.response.status, result.error, "Could not load the file");
      }
      // `response.text()` would drop a byte order mark, and an edit would save the file without
      // it. An empty file is an empty answer, not a failure.
      const bytes = result.data as ArrayBuffer | undefined;
      return bytes ? new TextDecoder("utf-8", { ignoreBOM: true }).decode(bytes) : "";
    },
    retry: missing,
    staleTime: Infinity,
  };
}

export function useSkillFile(
  workspaceId: string,
  skillId: string,
  version: number,
  path: string | null,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    ...fileQuery(workspaceId, skillId, version, path ?? "", baseUrl),
    enabled: path !== null,
  });
}

export interface FileRef {
  version: number;
  path: string;
}

/** The text of several files of a skill's versions, one query each. */
export function useSkillFiles(
  workspaceId: string,
  skillId: string,
  refs: readonly FileRef[],
  baseUrl = apiBaseUrl(),
) {
  return useQueries({
    queries: refs.map((ref) => fileQuery(workspaceId, skillId, ref.version, ref.path, baseUrl)),
  });
}

export function useSkillUses(workspaceId: string, skillId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: skillUsesKey(workspaceId, skillId),
    queryFn: async () =>
      answer(
        await call(() =>
          createApiClient(baseUrl).GET("/skills/{skill_id}/used-by", {
            params: { path: { skill_id: skillId }, query: { workspace_id: workspaceId } },
          }),
        ),
        "Could not load the workflows that use it",
      ).items,
    staleTime: 0,
  });
}

function useRefresh(workspaceId: string) {
  const queryClient = useQueryClient();
  return (skillId: string) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: skillListKey(workspaceId) }),
      queryClient.invalidateQueries({ queryKey: skillVersionsKey(workspaceId, skillId) }),
      queryClient.invalidateQueries({ queryKey: [...skillKey(workspaceId, skillId), "version"] }),
    ]);
}

/** `POST /skills`, or `POST /skills/{id}/versions` when `skillId` names the skill to add to. */
export function useImportSkill(workspaceId: string, baseUrl = apiBaseUrl()) {
  const refresh = useRefresh(workspaceId);
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ skillId, body }: { skillId: string | null; body: SkillImport }) => {
      const client = createApiClient(baseUrl);
      const query = { workspace_id: workspaceId };
      const result = await call(() =>
        skillId === null
          ? client.POST("/skills", { params: { query }, body })
          : client.POST("/skills/{skill_id}/versions", {
              params: { path: { skill_id: skillId }, query },
              body,
            }),
      );
      return answer(result, "Could not import the skill");
    },
    onSuccess: async (version, { body }) => {
      if (body.from_draft) {
        await queryClient.invalidateQueries({ queryKey: definitionsKey(workspaceId) });
      }
      await refresh(version.skill_id);
    },
  });
}

/** `POST /skills/{id}/publish`. */
export function usePublishSkill(workspaceId: string, skillId: string, baseUrl = apiBaseUrl()) {
  const refresh = useRefresh(workspaceId);
  return useMutation({
    mutationFn: async (version: number) =>
      answer(
        await call(() =>
          createApiClient(baseUrl).POST("/skills/{skill_id}/publish", {
            params: { path: { skill_id: skillId }, query: { workspace_id: workspaceId } },
            body: { version },
          }),
        ),
        "Could not publish the version",
      ),
    onSuccess: () => refresh(skillId),
  });
}

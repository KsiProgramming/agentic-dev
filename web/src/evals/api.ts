"use client";

import { useQuery } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

/** The Evals page's figures (17.4), read only. */
export type EvalSubject = components["schemas"]["EvalSubjectOut"];
export type EvalDetail = components["schemas"]["EvalDetailOut"];
export type EvalVersion = components["schemas"]["EvalVersionDetailOut"];
export type EvalCase = components["schemas"]["EvalCaseOut"];
export type EvalFigures = components["schemas"]["EvalFiguresOut"];
export type EvalKind = EvalDetail["kind"];
export type EvalProvider = NonNullable<EvalDetail["provider"]>;

export function useEvals(workspaceId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: ["workspace", workspaceId, "evals"],
    queryFn: async () => {
      const { data, error, response } = await createApiClient(baseUrl).GET("/evals", {
        params: { query: { workspace_id: workspaceId } },
      });
      if (!data) throw new ApiError(response.status, error, "Could not load the evals");
      return data.items;
    },
  });
}

export function useEvalDetail(
  workspaceId: string,
  kind: EvalKind,
  id: string,
  provider: EvalProvider | null,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: ["workspace", workspaceId, "evals", kind, id, provider],
    queryFn: async () => {
      const client = createApiClient(baseUrl);
      const query = provider ? { provider } : {};
      const { data, error, response } =
        kind === "workflow"
          ? await client.GET("/evals/workflows/{workflow_id}", {
              params: {
                path: { workflow_id: id },
                query: { ...query, workspace_id: workspaceId },
              },
            })
          : await client.GET("/evals/templates/{template_id}", {
              params: { path: { template_id: id }, query },
            });
      if (!data) {
        throw new ApiError(
          response.status,
          error,
          response.status === 404 ? `No evals for ${id}` : "Could not load the evals",
        );
      }
      return data;
    },
    // A change of provider keeps the page while the other one loads.
    placeholderData: (previous) => (previous?.id === id ? previous : undefined),
  });
}

"use client";

import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError, detailOf } from "@/api/errors";
import type { components } from "@/api/schema";

import { call, workflowKey } from "./api";

/** A workflow's golden cases, evaluations and publishing gate (17.3). */
export type GoldenCase = components["schemas"]["CaseOut"];
export type CaseResult = components["schemas"]["CaseResultOut"];
export type Gate = components["schemas"]["GateOut"];
export type GateCase = components["schemas"]["GateCaseOut"];
export type GateRecord = components["schemas"]["GateRecordOut"];
export type Evaluation = components["schemas"]["EvaluationOut"];
export type PublishTarget = components["schemas"]["GateOut"]["target"];
export type CaseProposal = components["schemas"]["CaseProposalOut"];
export type CaseDefinition = components["schemas"]["CaseRequest"]["case"];
export type GateOverride = components["schemas"]["GateOverride"];

export const OVERRIDE_MAX = 500;
/** How often a running evaluation is asked about. */
export const EVALUATION_POLL_MS = 2000;

const casesKey = (workspaceId: string, workflowId: string) =>
  [...workflowKey(workspaceId, workflowId), "cases"] as const;
const rubricKey = (workspaceId: string, workflowId: string) =>
  [...workflowKey(workspaceId, workflowId), "rubric"] as const;
export const gateKey = (workspaceId: string, workflowId: string) =>
  [...workflowKey(workspaceId, workflowId), "gate"] as const;

export function isActive(evaluation: Evaluation | null | undefined): boolean {
  const status = evaluation?.status;
  return status === "queued" || status === "running" || status === "waiting";
}

/** The `problems` list of a refused case, rubric or evaluation. */
export function problemsOf(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const detail = detailOf(error.body);
  if (!detail || typeof detail !== "object" || !("problems" in detail)) return [];
  const { problems } = detail;
  return Array.isArray(problems) ? problems.filter((p) => typeof p === "string") : [];
}

function refresh(client: QueryClient, workspaceId: string, workflowId: string) {
  for (const queryKey of [
    casesKey(workspaceId, workflowId),
    rubricKey(workspaceId, workflowId),
    gateKey(workspaceId, workflowId),
  ]) {
    void client.invalidateQueries({ queryKey });
  }
}

const scope = (workspaceId: string, workflowId: string) => ({
  path: { workflow_id: workflowId },
  query: { workspace_id: workspaceId },
});

export function useCases(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: casesKey(workspaceId, workflowId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows/{workflow_id}/cases", {
          params: scope(workspaceId, workflowId),
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the golden cases");
      return data;
    },
  });
}

/** `POST /cases`, or `PUT /cases/{id}` with `caseId`. */
export function useSaveCase(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({
      caseId,
      definition,
      sealed,
    }: {
      caseId?: string;
      definition: CaseDefinition;
      sealed: boolean;
    }) => {
      // Unticked leaves the file's own `sealed` (or the case's) as it is.
      const body = { case: definition, sealed: sealed ? true : null };
      const { data, error, response } = await call(() =>
        caseId === undefined
          ? createApiClient(baseUrl).POST("/workflows/{workflow_id}/cases", {
              params: scope(workspaceId, workflowId),
              body,
            })
          : createApiClient(baseUrl).PUT("/workflows/{workflow_id}/cases/{case_id}", {
              params: {
                path: { workflow_id: workflowId, case_id: caseId },
                query: { workspace_id: workspaceId },
              },
              body,
            }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the case");
      return data;
    },
    onSuccess: () => refresh(client, workspaceId, workflowId),
  });
}

export function useDeleteCase(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (caseId: string) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).DELETE("/workflows/{workflow_id}/cases/{case_id}", {
          params: {
            path: { workflow_id: workflowId, case_id: caseId },
            query: { workspace_id: workspaceId },
          },
        }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not delete the case");
    },
    onSuccess: () => refresh(client, workspaceId, workflowId),
  });
}

export function useRubric(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: rubricKey(workspaceId, workflowId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows/{workflow_id}/rubric", {
          params: scope(workspaceId, workflowId),
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the rubric");
      return data;
    },
  });
}

/** `PUT /rubric`, or `DELETE` it with `null`. */
export function useSaveRubric(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (rubric: CaseDefinition | null) => {
      const api = createApiClient(baseUrl);
      const params = scope(workspaceId, workflowId);
      const { error, response } = await call(async () =>
        rubric === null
          ? api.DELETE("/workflows/{workflow_id}/rubric", { params })
          : api.PUT("/workflows/{workflow_id}/rubric", { params, body: { rubric } }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not save the rubric");
    },
    onSuccess: () => refresh(client, workspaceId, workflowId),
  });
}

/** `GET /gate`: whether the version may be published; asked again while its cases run. */
export function useGate({
  workspaceId,
  workflowId,
  version,
  target,
  provider,
  enabled,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  workflowId: string;
  version: number;
  target: PublishTarget;
  /** Only when the person chose one; else the workspace's default. */
  provider?: Evaluation["provider"];
  enabled: boolean;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: [...gateKey(workspaceId, workflowId), version, target, provider ?? "default"],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows/{workflow_id}/gate", {
          params: {
            path: { workflow_id: workflowId },
            query: { workspace_id: workspaceId, version, target, provider },
          },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not check the golden cases");
      return data;
    },
    enabled,
    // The answer changes with every case run and case change: never from the cache alone.
    staleTime: 0,
    refetchInterval: (query) =>
      isActive(query.state.data?.evaluation) ? EVALUATION_POLL_MS : false,
  });
}

export function useStartEvaluation(
  workspaceId: string,
  workflowId: string,
  baseUrl = apiBaseUrl(),
) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["StartEvaluationRequest"]) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/evaluations", {
          params: scope(workspaceId, workflowId),
          body,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not run the cases");
      return data;
    },
    onSettled: () => refresh(client, workspaceId, workflowId),
  });
}

export function useCancelEvaluation(
  workspaceId: string,
  workflowId: string,
  baseUrl = apiBaseUrl(),
) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (evaluationId: string) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST(
          "/workflows/{workflow_id}/evaluations/{evaluation_id}/cancel",
          {
            params: {
              path: { workflow_id: workflowId, evaluation_id: evaluationId },
              query: { workspace_id: workspaceId },
            },
          },
        ),
      );
      if (!data) throw new ApiError(response.status, error, "Could not cancel");
      return data;
    },
    onSettled: () => refresh(client, workspaceId, workflowId),
  });
}

/** `POST /cases/from-run`: a case proposed from a run. Nothing is stored. */
export function useCaseProposal(
  workspaceId: string,
  workflowId: string,
  runId: string,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [...workflowKey(workspaceId, workflowId), "from-run", runId],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/cases/from-run", {
          params: scope(workspaceId, workflowId),
          body: { run_id: runId },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not propose a case");
      return data;
    },
    // A form is filled from it once: never asked again under the person's hands.
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
  });
}

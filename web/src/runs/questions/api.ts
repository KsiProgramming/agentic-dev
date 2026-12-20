"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

export type RunQuestion = components["schemas"]["QuestionView"];
export type QuestionCreate = components["schemas"]["QuestionCreate"];
export type QuestionAnchor = components["schemas"]["QuestionAnchor"];

/** A question the worker still owns: queued or running. */
export const isLive = (q: RunQuestion) => q.status === "queued" || q.status === "running";

export function questionsKey(runId: string) {
  return ["run", runId, "questions"] as const;
}

async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

/** `GET /runs/{id}/questions`: the run's conversation, oldest first. It polls every 2 s while a
 * question is live, so the answer appears without a reload. */
export function useRunQuestions(
  runId: string,
  { enabled = true, baseUrl = apiBaseUrl() }: { enabled?: boolean; baseUrl?: string } = {},
) {
  return useQuery({
    queryKey: questionsKey(runId),
    enabled,
    refetchInterval: (query) => (query.state.data?.some(isLive) ? 2000 : false),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/runs/{run_id}/questions", {
          params: { path: { run_id: runId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the questions");
      return data.items;
    },
  });
}

/** `POST /runs/{id}/questions`. */
export function useAskRun(runId: string, baseUrl = apiBaseUrl()) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: QuestionCreate) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/runs/{run_id}/questions", {
          params: { path: { run_id: runId } },
          body,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not ask the run");
      return data;
    },
    onSuccess: () => client.invalidateQueries({ queryKey: questionsKey(runId) }),
  });
}

/** `POST /runs/{id}/questions/{qid}/cancel`. */
export function useCancelQuestion(runId: string, baseUrl = apiBaseUrl()) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (questionId: string) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).POST("/runs/{run_id}/questions/{question_id}/cancel", {
          params: { path: { run_id: runId, question_id: questionId } },
        }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not stop the question");
    },
    onSettled: () => client.invalidateQueries({ queryKey: questionsKey(runId) }),
  });
}

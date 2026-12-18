"use client";

import { useQuery } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import type { components } from "@/api/schema";

/** A turn of an agent (14.2): the events of one step from the turn's start to its answer. */
export type RunTurn = components["schemas"]["RunTurn"];

export function runTurnKey(runId: string, seq: number) {
  return ["run", runId, "turn", seq] as const;
}

/** `GET /runs/{id}/turns/{seq}`: the turn that holds the tool call at `seq`. The review shows
 * it beside a hunk where there is no event stream (the Inbox, the changes sheet). A turn of an
 * ended step never changes, so it is kept. */
export function useRunTurn(
  runId: string,
  seq: number | null,
  { baseUrl = apiBaseUrl() }: { baseUrl?: string } = {},
) {
  return useQuery({
    queryKey: runTurnKey(runId, seq ?? 0),
    enabled: seq !== null,
    staleTime: Infinity,
    queryFn: async () => {
      let result;
      try {
        result = await createApiClient(baseUrl).GET("/runs/{run_id}/turns/{seq}", {
          params: { path: { run_id: runId, seq: seq ?? 0 } },
        });
      } catch (err) {
        throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
      }
      if (!result.data) {
        throw new Error(
          result.response.status === 404
            ? "That turn is not in the run's log."
            : `Could not load the turn (HTTP ${result.response.status}).`,
        );
      }
      return result.data;
    },
  });
}

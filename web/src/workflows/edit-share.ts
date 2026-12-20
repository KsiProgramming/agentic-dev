"use client";

import { useQuery } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";
import { dateFormat, displayLocale } from "@/lib/locale";
import { formatCount } from "@/runs/cost";

/** The share of the agent's lines people edited over a workflow's runs (14.3). */
export type EditShare = components["schemas"]["EditShareResponse"];
export type ShareBucket = components["schemas"]["ShareBucketOut"];

/** What `useEditShare` asks about: a stored workflow, or a template's runs. */
export type EditShareTarget = { workflowId: string } | { templateId: string };

export function editShareKey(workspaceId: string, target: EditShareTarget) {
  return ["workspace", workspaceId, "edit-share", target] as const;
}

/** `GET /edit-share`: by week (in the display time zone), by version, last 30 days and all time.
 * Nothing is asked while `enabled` is false (a closed sheet). */
export function useEditShare(
  workspaceId: string,
  target: EditShareTarget,
  enabled = true,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: editShareKey(workspaceId, target),
    queryFn: async (): Promise<EditShare> => {
      let result;
      try {
        result = await createApiClient(baseUrl).GET("/edit-share", {
          params: {
            query: {
              workspace_id: workspaceId,
              time_zone: displayLocale().timeZone,
              workflow_id: "workflowId" in target ? target.workflowId : undefined,
              template_id: "templateId" in target ? target.templateId : undefined,
            },
          },
        });
      } catch (err) {
        throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
      }
      if (!result.data) {
        throw new ApiError(result.response.status, result.error, "Could not load the share edited");
      }
      return result.data;
    },
    enabled,
  });
}

/** A week's Monday ("2026-12-14", a date in the display time zone) as "Dec 14". */
export function formatWeek(weekStart: string): string {
  return dateFormat({ month: "short", day: "numeric", timeZone: "UTC" }).format(
    new Date(`${weekStart}T00:00:00Z`),
  );
}

/** "5 runs" / "1 run". */
export function runsLabel(runs: number): string {
  return `${formatCount(runs)} ${runs === 1 ? "run" : "runs"}`;
}

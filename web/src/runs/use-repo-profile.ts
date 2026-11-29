"use client";

import { useQuery } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import type { components } from "@/api/schema";

import type { RunEvent } from "./types";

/** A repository at one commit as `GET /workspaces/{id}/repo-profiles` returns it. */
export type RepoProfileOut = components["schemas"]["RepoProfileOut"];

/** The facts in `RepoProfileOut.facts`: `schemas/repo-profile.v1.json` (9.1). The README excerpt
 * and the summary are repo content and a model's words: show them as text. */
export interface RepoProfileFacts {
  profiler_version: number;
  sha: string;
  modules: ProfiledModule[];
  languages: { language: string; files: number }[];
  files: number;
  ci_files: string[];
  rule_files: string[];
  readme_path: string | null;
  readme_excerpt: string | null;
  top_level_folders: string[];
  truncated: Record<string, boolean>;
}

export interface ProfiledModule {
  path: string;
  kind: string;
  languages: { language: string; files: number }[];
  package_manager: string | null;
  lockfile: string | null;
  frameworks: string[];
  test_runner: string | null;
  checks: {
    lint: string[];
    lint_skipped: string[];
    restore: boolean;
    test: boolean;
    coverage: boolean;
  };
}

/** What the run's `repo_profile` event says: which profile the run used and how it got it. */
export interface RunProfile {
  repo: string;
  sha: string;
  status: "built" | "reused" | "failed";
  builtByRunId: string | null;
  summary: "ok" | "failed" | "skipped";
}

/** The run's profile event, or `null` when it has none (a run with no repo, or from before 9.1). */
export function runProfile(events: readonly RunEvent[]): RunProfile | null {
  const event = events.findLast((e) => e.type === "repo_profile");
  if (!event) return null;
  const p = event.payload as Record<string, unknown>;
  if (typeof p.repo !== "string" || typeof p.sha !== "string") return null;
  return {
    repo: p.repo,
    sha: p.sha,
    status: p.status === "reused" || p.status === "failed" ? p.status : "built",
    builtByRunId: typeof p.built_by_run_id === "string" ? p.built_by_run_id : null,
    summary: p.summary === "ok" || p.summary === "failed" ? p.summary : "skipped",
  };
}

export function repoProfileKey(workspaceId: string, repo: string, sha: string) {
  return ["repo-profile", workspaceId, repo, sha] as const;
}

/** The profile of `repo` at `sha`; `null` when there is none. Fetched only while `enabled` (the
 * sheet that shows it is open). */
export function useRepoProfile(
  workspaceId: string,
  repo: string,
  sha: string,
  { enabled = true, baseUrl = apiBaseUrl() }: { enabled?: boolean; baseUrl?: string } = {},
) {
  return useQuery({
    queryKey: repoProfileKey(workspaceId, repo, sha),
    enabled,
    queryFn: async (): Promise<RepoProfileOut | null> => {
      let result;
      try {
        result = await createApiClient(baseUrl).GET("/workspaces/{workspace_id}/repo-profiles", {
          params: { path: { workspace_id: workspaceId }, query: { repo, sha } },
        });
      } catch (err) {
        throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
      }
      if (result.response.status === 404) return null;
      if (!result.data) {
        throw new Error(`Could not load the repository profile (HTTP ${result.response.status}).`);
      }
      return result.data;
    },
  });
}

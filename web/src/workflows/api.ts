"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError, detailOf } from "@/api/errors";
import type { components } from "@/api/schema";
import { useDebounced } from "@/lib/use-debounced";

import { nodeTypesKey } from "./node-types";
import type { GraphOp } from "./ops";

/** One stored version of a workflow (5.1), with why it could not run now. */
export type WorkflowVersion = components["schemas"]["WorkflowVersionResponse"];

export function workflowKey(workspaceId: string, workflowId: string) {
  return ["workspace", workspaceId, "workflow", workflowId] as const;
}

/** One version of a workflow; a version never changes, so it is never refetched. */
function versionKey(workspaceId: string, workflowId: string, version: number) {
  return [...workflowKey(workspaceId, workflowId), "version", version] as const;
}

function versionsKey(workspaceId: string, workflowId: string) {
  return [...workflowKey(workspaceId, workflowId), "versions"] as const;
}

/** A row of a workflow's history (5.7). */
export type WorkflowVersionItem = components["schemas"]["WorkflowVersionItem"];

/** Fetch errors become "Could not reach the API." instead of the browser's TypeError. */
export async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

/** `GET /workflows/{id}`: the latest version, or `version`; `null` when there is no such
 * workflow or version. */
export async function fetchWorkflow(
  baseUrl: string,
  workspaceId: string,
  workflowId: string,
  version?: number,
): Promise<WorkflowVersion | null> {
  const { data, error, response } = await call(() =>
    createApiClient(baseUrl).GET("/workflows/{workflow_id}", {
      params: {
        path: { workflow_id: workflowId },
        query: { workspace_id: workspaceId, version },
      },
    }),
  );
  if (response.status === 404) return null;
  if (!data) throw new ApiError(response.status, error, "Could not load the workflow");
  return data;
}

/** The workflow's latest version. It is not refetched on focus: the builder's unsaved edits are
 * made against it, and a newer version is met on Save (`409`). */
export function useWorkflow(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: workflowKey(workspaceId, workflowId),
    queryFn: () => fetchWorkflow(baseUrl, workspaceId, workflowId),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
}

/** Version `version` of the workflow (5.7); nothing is asked while it is `null`. */
export function useWorkflowVersion(
  workspaceId: string,
  workflowId: string,
  version: number | null,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: versionKey(workspaceId, workflowId, version ?? 0),
    queryFn: () => fetchWorkflow(baseUrl, workspaceId, workflowId, version ?? undefined),
    enabled: version !== null,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
}

/** `GET /workflows/{id}/versions`: the workflow's history, newest first. */
export function useWorkflowVersions(
  workspaceId: string,
  workflowId: string,
  enabled = true,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: versionsKey(workspaceId, workflowId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows/{workflow_id}/versions", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the history");
      return data.items;
    },
    enabled,
  });
}

/** Why a workflow cannot run, on the node to fix (3.4). */
export type ValidationIssue = components["schemas"]["ValidationIssue"];

/** How long the builder waits after the last edit before it checks the edited spec. */
export const VALIDATE_DEBOUNCE_MS = 400;

/** The issues of the workflow as edited (5.6): the version's own while there are no unsaved
 * edits; otherwise `POST /workflows/{id}/validate` on `spec`, once it has not changed for
 * `VALIDATE_DEBOUNCE_MS`, keeping the last answer meanwhile. A failed check blocks nothing. */
export function useValidation(
  workspaceId: string,
  version: WorkflowVersion,
  spec: unknown,
  dirty: boolean,
  baseUrl = apiBaseUrl(),
) {
  const checked = useDebounced(dirty ? spec : null, VALIDATE_DEBOUNCE_MS);
  const query = useQuery({
    queryKey: [...workflowKey(workspaceId, version.workflow_id), "validate", checked],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/validate", {
          params: { path: { workflow_id: version.workflow_id } },
          body: {
            workflow: checked as components["schemas"]["ValidateWorkflowRequest"]["workflow"],
            workspace_id: workspaceId,
          },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not check the workflow");
      return data;
    },
    enabled: dirty && checked !== null,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  if (!dirty) {
    return { issues: version.issues, checking: false, error: null, retry: () => {} };
  }
  return {
    issues: query.data?.issues ?? version.issues,
    checking: checked !== spec || query.isFetching,
    error: query.isError ? "Could not check the workflow." : null,
    retry: () => void query.refetch(),
  };
}

/** `PATCH /workflows/{id}`: the ops applied to `base_version`, stored as the next version. A
 * refusal is an `ApiError` whose body is `version_conflict` (409) or the op's error (422). */
export function useSaveWorkflow(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      baseVersion,
      ops,
      architectTurns,
    }: {
      baseVersion: number;
      ops: GraphOp[];
      /** The Architect turns (9.5) the ops hold, kept in the audit entry. */
      architectTurns?: string[];
    }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PATCH("/workflows/{workflow_id}", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
          body: {
            base_version: baseVersion,
            ops,
            ...(architectTurns?.length ? { architect_turns: architectTurns } : {}),
          },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the workflow");
      return data;
    },
    onSuccess: (version) => {
      queryClient.setQueryData(workflowKey(workspaceId, workflowId), version);
      void queryClient.invalidateQueries({ queryKey: versionsKey(workspaceId, workflowId) });
      // An extract (6.6) stored a new workflow too, which the list and the cards name.
      if (version.extracted)
        void queryClient.invalidateQueries({ queryKey: workflowsKey(workspaceId) });
    },
  });
}

/** `POST /workflows/{id}/publish` (6.6): `version` published, making the workflow a composite.
 * A refusal is an `ApiError` whose body is `cannot_publish` (422, with the issues) or
 * `already_published` (409). The palette, the list and the version's history are refreshed. */
export function usePublishWorkflow(
  workspaceId: string,
  workflowId: string,
  baseUrl = apiBaseUrl(),
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      version,
      override,
    }: {
      version: number;
      /** Publishes a version the golden cases refuse (17.3). */
      override?: components["schemas"]["GateOverride"];
    }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/publish", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
          body: { version, override },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not publish the version");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workflowKey(workspaceId, workflowId) });
      void queryClient.invalidateQueries({ queryKey: workflowsKey(workspaceId) });
      void queryClient.invalidateQueries({ queryKey: nodeTypesKey(workspaceId) });
    },
    // A refusal by the golden cases (17.3): ask the gate again, to show which.
    onError: () => {
      void queryClient.invalidateQueries({
        queryKey: [...workflowKey(workspaceId, workflowId), "gate"],
      });
    },
  });
}

/** A workflow whose latest version calls a composite (6.6), with the version it calls. */
export type WorkflowCaller = components["schemas"]["WorkflowCallerItem"];

/** `GET /workflows/{id}/callers` (6.6): who calls the workflow, by name. */
export function useWorkflowCallers(
  workspaceId: string,
  workflowId: string,
  enabled = true,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [...workflowKey(workspaceId, workflowId), "callers"],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows/{workflow_id}/callers", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load who calls it");
      return data.items;
    },
    enabled,
  });
}

/** `POST /workflows/{id}/restore` (5.7): version `version`'s spec stored as the next version,
 * from `baseVersion`, the latest. A refusal is an `ApiError` whose body is `version_conflict`
 * (409) or `already_latest` (422). */
export function useRestoreWorkflow(
  workspaceId: string,
  workflowId: string,
  baseUrl = apiBaseUrl(),
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ baseVersion, version }: { baseVersion: number; version: number }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/restore", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
          body: { base_version: baseVersion, version },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not restore the version");
      return data;
    },
    onSuccess: (version) => {
      queryClient.setQueryData(workflowKey(workspaceId, workflowId), version);
      void queryClient.invalidateQueries({ queryKey: versionsKey(workspaceId, workflowId) });
    },
    onError: (err) => {
      // Someone saved meanwhile: the history and the latest version are out of date.
      if (err instanceof ApiError && err.code === "version_conflict") {
        void queryClient.invalidateQueries({ queryKey: workflowKey(workspaceId, workflowId) });
      }
    },
  });
}

/** `POST /workflows` from a template with its defaults; the id of the workflow to open, the
 * existing one when the workspace already has it (`workflow_exists`). */
export function useWorkflowFromTemplate(workspaceId: string, baseUrl = apiBaseUrl()) {
  return useMutation({
    mutationFn: async (templateId: string): Promise<string> => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows", {
          params: { query: { workspace_id: workspaceId } },
          body: { template: { id: templateId } },
        }),
      );
      if (data) return data.workflow_id;
      const failure = new ApiError(response.status, error, "Could not open the builder");
      const existing = existingWorkflow(error);
      if (failure.code === "workflow_exists" && existing) return existing;
      throw failure;
    },
  });
}

function existingWorkflow(error: unknown): string | null {
  const detail = detailOf(error);
  if (detail && typeof detail === "object" && "workflow_id" in detail) {
    return typeof detail.workflow_id === "string" ? detail.workflow_id : null;
  }
  return null;
}

/** A workflow in the workspace's list (5.8), named as its latest version names it. */
export type WorkflowSummary = components["schemas"]["WorkflowSummary"];

function workflowsKey(workspaceId: string) {
  return ["workspace", workspaceId, "workflows"] as const;
}

/** `GET /workflows`: the workspace's workflows, the most recently changed first. */
export function useWorkflows(workspaceId: string, enabled = true, baseUrl = apiBaseUrl()) {
  return useQuery({
    enabled,
    queryKey: workflowsKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows", {
          params: { query: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the workflows");
      return data.items;
    },
  });
}

/** What a new blank workflow is made from (5.8). */
export type BlankWorkflow = components["schemas"]["BlankWorkflow"];

/** `POST /workflows {blank}`: a new workflow with one starter agent, stored as version 1. A
 * refusal is an `ApiError`: `workflow_exists` (409) or the fields it refuses (422). */
export function useCreateBlankWorkflow(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (blank: BlankWorkflow) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows", {
          params: { query: { workspace_id: workspaceId } },
          body: { blank },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not create the workflow");
      return data;
    },
    onSuccess: (version) => {
      queryClient.setQueryData(workflowKey(workspaceId, version.workflow_id), version);
      void queryClient.invalidateQueries({ queryKey: workflowsKey(workspaceId) });
    },
  });
}

/** A workflow's published template and its history (15.2). */
export type WorkflowTemplate = components["schemas"]["WorkflowTemplateResponse"];
export type PublishedTemplate = components["schemas"]["PublishedTemplateOut"];
export type TemplateHistoryItem = components["schemas"]["TemplateHistoryItem"];
export type HeldVersion = components["schemas"]["HeldVersionOut"];
export type TemplateParameter = components["schemas"]["TemplateParameter"];
export type PublishTemplateRequest = components["schemas"]["PublishTemplateRequest"];
export type TemplateIconName = components["schemas"]["TemplateIcon"];
export type ParameterIssue = components["schemas"]["ParameterIssue"];

/** Every query about the workflow's template, with or without a version's evidence. */
export function templateKey(workspaceId: string, workflowId: string) {
  return [...workflowKey(workspaceId, workflowId), "template"] as const;
}

/** `GET /workflows/{id}/template`: what the gallery offers now and every template version it
 * has had; with `version`, also that version's counted runs (`evidence`). */
export function useWorkflowTemplate(
  workspaceId: string,
  workflowId: string,
  version?: number,
  enabled = true,
  baseUrl = apiBaseUrl(),
) {
  return useQuery({
    queryKey: [...templateKey(workspaceId, workflowId), version ?? "all"],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workflows/{workflow_id}/template", {
          params: {
            path: { workflow_id: workflowId },
            query: { workspace_id: workspaceId, version },
          },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the template");
      return data;
    },
    enabled,
  });
}

/** The gallery's list of the workspace's templates (`useTemplates` in `@/api/queries`). */
function galleryKey(workspaceId: string) {
  return ["templates", workspaceId] as const;
}

function refreshTemplates(
  queryClient: ReturnType<typeof useQueryClient>,
  workspaceId: string,
  workflowId: string,
) {
  void queryClient.invalidateQueries({ queryKey: templateKey(workspaceId, workflowId) });
  void queryClient.invalidateQueries({ queryKey: galleryKey(workspaceId) });
}

/** `POST /workflows/{id}/template` (15.2): `version` offered in the workspace's gallery. A
 * refusal is an `ApiError` whose body is `cannot_publish` (422, with the issues) or
 * `invalid_parameters` (422, with `parameter_issues`). */
export function usePublishTemplate(
  workspaceId: string,
  workflowId: string,
  baseUrl = apiBaseUrl(),
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: PublishTemplateRequest) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/template", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
          body,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not publish the template");
      return data;
    },
    onSuccess: () => refreshTemplates(queryClient, workspaceId, workflowId),
    // A refusal by the golden cases (17.3): ask the gate again, to show which.
    onError: () => {
      void queryClient.invalidateQueries({
        queryKey: [...workflowKey(workspaceId, workflowId), "gate"],
      });
    },
  });
}

/** `POST /workflows/{id}/template/unpublish` (15.2): the gallery stops offering it. */
export function useUnpublishTemplate(
  workspaceId: string,
  workflowId: string,
  baseUrl = apiBaseUrl(),
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workflows/{workflow_id}/template/unpublish", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
        }),
      );
      if (!response.ok) {
        throw new ApiError(response.status, error, "Could not unpublish the template");
      }
    },
    onSuccess: () => refreshTemplates(queryClient, workspaceId, workflowId),
  });
}

/** The parameter issues of a refused publish (`invalid_parameters`, 422), or none. */
export function parameterIssuesOf(err: unknown): ParameterIssue[] {
  if (!(err instanceof ApiError) || err.code !== "invalid_parameters") return [];
  const detail = detailOf(err.body);
  const issues =
    detail && typeof detail === "object" && "parameter_issues" in detail
      ? detail.parameter_issues
      : null;
  return Array.isArray(issues) ? (issues as ParameterIssue[]) : [];
}

/** The workflow issues of a refused publish (`cannot_publish`, 422), or none. */
export function cannotPublishIssues(err: unknown): ValidationIssue[] {
  if (!(err instanceof ApiError) || err.code !== "cannot_publish") return [];
  const detail = detailOf(err.body);
  const issues = detail && typeof detail === "object" && "issues" in detail ? detail.issues : null;
  return Array.isArray(issues) ? (issues as ValidationIssue[]) : [];
}

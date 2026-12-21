"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "./client";
import { ApiError } from "./errors";
import type { components } from "./schema";

export type Template = components["schemas"]["TemplateOut"];
export type Connection = components["schemas"]["ConnectionOut"];
export type Repo = components["schemas"]["RepoOut"];
export type NewRepoOptions = components["schemas"]["NewRepoOptions"];
export type Requirement = Template["requires"][number];
export type WorkspacePricing = components["schemas"]["WorkspacePricing"];
export type ModelPricing = WorkspacePricing["models"][number];
export type Price = components["schemas"]["Price"];
export type PriceOverride = components["schemas"]["PriceOverride"];
export type WorkspacePolicy = components["schemas"]["WorkspacePolicyOut"];
export type RunLimits = components["schemas"]["RunLimits"];
export type RunLimitOverrides = components["schemas"]["RunLimitOverrides"];
export type JiraConnection = components["schemas"]["JiraConnectionOut"];
export type GithubUserConnection = components["schemas"]["GithubUserConnectionOut"];
export type GithubUserConnections = components["schemas"]["GithubUserConnectionsOut"];
export type JiraSite = components["schemas"]["JiraSiteOut"];
export type JiraProject = components["schemas"]["JiraProjectOut"];
export type JiraProjectPage = components["schemas"]["JiraProjectPage"];
export type JiraWebhook = components["schemas"]["JiraWebhookOut"];
export type JiraField = components["schemas"]["JiraFieldOut"];
export type JiraProjectFields = components["schemas"]["JiraProjectFieldsOut"];
export type JiraFieldRole = keyof JiraProjectFields;
export type JiraTrigger = components["schemas"]["JiraTriggerOut"];
export type JiraTriggerIn = components["schemas"]["JiraTriggerIn"];
export type JiraTriggerPatch = components["schemas"]["JiraTriggerPatch"];

/** What the API says about the workspace's GitHub repos. */
export type GithubRepos =
  | { state: "connected"; repos: Repo[] }
  | { state: "not-connected" }
  /** The App was uninstalled or lost access: install it again. */
  | { state: "gone" }
  /** The server has no GitHub App. */
  | { state: "not-configured"; detail: string };

/** Every query about one workspace's connections lives under this key. */
export function connectionsKey(workspaceId: string) {
  return ["workspace", workspaceId, "connections"] as const;
}

export function pricingKey(workspaceId: string) {
  return ["workspace", workspaceId, "pricing"] as const;
}

export function policyKey(workspaceId: string) {
  return ["workspace", workspaceId, "policy"] as const;
}

export function questionSpendKey(workspaceId: string, timeZone: string) {
  return ["workspace", workspaceId, "question-spend", timeZone] as const;
}

export function reposKey(workspaceId: string) {
  return ["workspace", workspaceId, "repos"] as const;
}

export function githubUserKey(workspaceId: string) {
  return ["workspace", workspaceId, "github-user"] as const;
}

export function jiraKey(workspaceId: string) {
  return ["workspace", workspaceId, "jira"] as const;
}

export function jiraTriggersKey(workspaceId: string) {
  return ["workspace", workspaceId, "jira-triggers"] as const;
}

export function newRepoOptionsKey(workspaceId: string) {
  return ["workspace", workspaceId, "repos", "new-repo-options"] as const;
}

/** Fetch errors become "Could not reach the API." instead of the browser's TypeError. */
async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

/** `GET /templates`: the built-in templates and, with a workspace, the workspace's own after them
 * (9.9: stored workflow versions its runs and ratings promoted). */
export function useTemplates({
  baseUrl = apiBaseUrl(),
  workspaceId,
}: { baseUrl?: string; workspaceId?: string } = {}) {
  return useQuery({
    queryKey: workspaceId ? ["templates", workspaceId] : ["templates"],
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/templates", {
          params: { query: workspaceId ? { workspace_id: workspaceId } : {} },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the templates");
      return data;
    },
    // A workspace's templates change when a run ends or is rated.
    staleTime: workspaceId ? 30_000 : 5 * 60_000,
  });
}

/** `POST /workspace-templates/{id}/hide`: stop offering the version a workspace template is. */
export function useHideTemplate(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ workflowId, version }: { workflowId: string; version: number }) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workspace-templates/{workflow_id}/hide", {
          params: { path: { workflow_id: workflowId }, query: { workspace_id: workspaceId } },
          body: { version },
        }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not hide the template");
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["templates", workspaceId] }),
  });
}

export function useConnections({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: connectionsKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/connections", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the connections");
      return data;
    },
  });
}

/** The workspace's GitHub repos. Only asked once GitHub is linked (`enabled`): asking first would
 * log an error response in the browser console. */
export function useRepos({
  workspaceId,
  baseUrl = apiBaseUrl(),
  enabled = true,
}: {
  workspaceId: string;
  baseUrl?: string;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: reposKey(workspaceId),
    enabled,
    queryFn: async (): Promise<GithubRepos> => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/repos", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (data) return { state: "connected", repos: data };
      const refused = new ApiError(response.status, error, "Could not load the repos");
      if (response.status === 503) return { state: "not-configured", detail: refused.message };
      if (refused.code === "no_connection") return { state: "not-connected" };
      if (refused.code === "installation_gone") return { state: "gone" };
      throw refused;
    },
  });
}

/** Whether runs of the workspace can create their repo, and where. Only asked once a user wants
 * a new repo (`enabled`). */
export function useNewRepoOptions({
  workspaceId,
  baseUrl = apiBaseUrl(),
  enabled = true,
}: {
  workspaceId: string;
  baseUrl?: string;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: newRepoOptionsKey(workspaceId),
    enabled,
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/repos/new-repo-options", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) {
        throw new ApiError(response.status, error, "Could not check where a repo can be created");
      }
      return data;
    },
  });
}

export function useSaveClaudeKey({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async (apiKey: string) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT("/workspaces/{workspace_id}/connections/claude", {
          params: { path: { workspace_id: workspaceId } },
          body: { api_key: apiKey },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "The API refused the key");
      return data;
    },
    onSuccess: () => queries.invalidateQueries({ queryKey: connectionsKey(workspaceId) }),
  });
}

export function useRemoveClaudeKey({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).DELETE("/workspaces/{workspace_id}/connections/claude", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      // Already gone is what was asked for.
      if (!response.ok && response.status !== 404) {
        throw new ApiError(response.status, error, "Could not remove the key");
      }
    },
    onSuccess: () => queries.invalidateQueries({ queryKey: connectionsKey(workspaceId) }),
  });
}

/** Starts the GitHub App install and sends the browser to GitHub. `returnTo` is the web app path
 * GitHub's redirect comes back to (the settings page by default). */
export function useStartGithubInstall({
  workspaceId,
  baseUrl = apiBaseUrl(),
  navigate = (url: string) => window.location.assign(url),
}: {
  workspaceId: string;
  baseUrl?: string;
  navigate?: (url: string) => void;
}) {
  return useMutation({
    mutationFn: async (returnTo?: string) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workspaces/{workspace_id}/connections/github/install", {
          params: { path: { workspace_id: workspaceId } },
          body: returnTo ? { return_to: returnTo } : undefined,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not start the install");
      navigate(data.install_url);
    },
  });
}

export function useDisconnectGithub({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).DELETE("/workspaces/{workspace_id}/connections/github", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!response.ok && response.status !== 404) {
        throw new ApiError(response.status, error, "Could not disconnect");
      }
    },
    onSuccess: () => {
      void queries.invalidateQueries({ queryKey: connectionsKey(workspaceId) });
      void queries.invalidateQueries({ queryKey: reposKey(workspaceId) });
    },
  });
}

/** The model prices the workspace's runs are priced with. */
export function usePricing({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: pricingKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/pricing", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the prices");
      return data;
    },
  });
}

/** Replaces the workspace's price overrides; `[]` resets every model to its list price. */
export function useSavePricing({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async (overrides: PriceOverride[]) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT("/workspaces/{workspace_id}/pricing", {
          params: { path: { workspace_id: workspaceId } },
          body: { overrides },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the prices");
      return data;
    },
    onSuccess: (pricing) => queries.setQueryData(pricingKey(workspaceId), pricing),
  });
}

/** The run limits the workspace's new runs get. */
export function usePolicy({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: policyKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/policy", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the run limits");
      return data;
    },
  });
}

/** What the workspace's run questions cost this month (in `timeZone`) and in all (14.4). */
export function useQuestionSpend({
  workspaceId,
  timeZone,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  timeZone: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: questionSpendKey(workspaceId, timeZone),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/question-spend", {
          params: { path: { workspace_id: workspaceId }, query: { time_zone: timeZone } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the question spend");
      return data;
    },
  });
}

/** Replaces the workspace's own run limits; `{}` resets them to the platform's. */
export function useSavePolicy({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async (overrides: RunLimitOverrides) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT("/workspaces/{workspace_id}/policy", {
          params: { path: { workspace_id: workspaceId } },
          body: overrides,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the run limits");
      return data;
    },
    onSuccess: (policy) => queries.setQueryData(policyKey(workspaceId), policy),
  });
}

/** The workspace's Jira connection (7.1): its account, its sites and the projects picked on
 * each. Never a token. */
export function useJira({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: jiraKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/jira", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the Jira connection");
      return data;
    },
  });
}

/** Asks for Atlassian's consent URL and sends the browser there; Atlassian sends it back to the
 * settings page (or `returnTo`). */
export function useStartJiraAuthorize({
  workspaceId,
  baseUrl = apiBaseUrl(),
  navigate = (url: string) => window.location.assign(url),
}: {
  workspaceId: string;
  baseUrl?: string;
  navigate?: (url: string) => void;
}) {
  return useMutation({
    mutationFn: async (returnTo?: string) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workspaces/{workspace_id}/connections/jira/authorize", {
          params: { path: { workspace_id: workspaceId } },
          body: returnTo ? { return_to: returnTo } : undefined,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not start connecting Jira");
      navigate(data.authorize_url);
    },
  });
}

export function useDisconnectJira({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).DELETE("/workspaces/{workspace_id}/connections/jira", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!response.ok && response.status !== 404) {
        throw new ApiError(response.status, error, "Could not disconnect");
      }
    },
    onSuccess: () => {
      void queries.invalidateQueries({ queryKey: connectionsKey(workspaceId) });
      void queries.invalidateQueries({ queryKey: jiraKey(workspaceId) });
    },
  });
}

/** The workspace's personal GitHub connections (8.2), one per person, whose Copilot a run can
 * use. Never a token. */
export function useGithubUser({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: githubUserKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/github-user", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) {
        throw new ApiError(response.status, error, "Could not load the GitHub accounts");
      }
      return data;
    },
  });
}

/** Asks for GitHub's consent URL and sends the browser there; GitHub sends it back to the
 * settings page (or `returnTo`) with `?github_user=connected|error`. */
export function useStartGithubUserAuthorize({
  workspaceId,
  baseUrl = apiBaseUrl(),
  navigate = (url: string) => window.location.assign(url),
}: {
  workspaceId: string;
  baseUrl?: string;
  navigate?: (url: string) => void;
}) {
  return useMutation({
    mutationFn: async (returnTo?: string) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST(
          "/workspaces/{workspace_id}/connections/github-user/authorize",
          {
            params: { path: { workspace_id: workspaceId } },
            body: returnTo ? { return_to: returnTo } : undefined,
          },
        ),
      );
      if (!data) {
        throw new ApiError(response.status, error, "Could not start connecting GitHub");
      }
      navigate(data.authorize_url);
    },
  });
}

export function useDeleteGithubUser({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async (connectionId: string) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).DELETE("/workspaces/{workspace_id}/github-user/{connection_id}", {
          params: { path: { workspace_id: workspaceId, connection_id: connectionId } },
        }),
      );
      if (!response.ok && response.status !== 404) {
        throw new ApiError(response.status, error, "Could not remove the account");
      }
    },
    onSuccess: () => void queries.invalidateQueries({ queryKey: githubUserKey(workspaceId) }),
  });
}

/** Turns a Jira site on or off for the workspace; its picked projects are kept. */
export function useSetJiraSiteEnabled({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async ({ cloudId, enabled }: { cloudId: string; enabled: boolean }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PATCH("/workspaces/{workspace_id}/jira/sites/{cloud_id}", {
          params: { path: { workspace_id: workspaceId, cloud_id: cloudId } },
          body: { enabled },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not change the site");
      return data;
    },
    onSuccess: () =>
      void queries.invalidateQueries({ queryKey: jiraKey(workspaceId), exact: true }),
  });
}

/** A site's projects, read live from Jira, filtered by `query` (key or name). A refusal that
 * says the connection needs attention reloads the connection, so its card says so. */
export function useJiraProjects({
  workspaceId,
  cloudId,
  query,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  cloudId: string;
  query: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useQuery({
    queryKey: [...jiraKey(workspaceId), "projects", cloudId, query] as const,
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/jira/sites/{cloud_id}/projects", {
          params: {
            path: { workspace_id: workspaceId, cloud_id: cloudId },
            query: query ? { q: query } : {},
          },
        }),
      );
      if (data) return data;
      const refused = new ApiError(response.status, error, "Could not load the projects");
      if (refused.code === "needs_attention") {
        void queries.invalidateQueries({ queryKey: jiraKey(workspaceId), exact: true });
        void queries.invalidateQueries({ queryKey: connectionsKey(workspaceId) });
      }
      throw refused;
    },
  });
}

/** Replaces the projects the workspace may use on a site. */
export function usePutJiraProjects({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async ({ cloudId, projectIds }: { cloudId: string; projectIds: string[] }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT("/workspaces/{workspace_id}/jira/sites/{cloud_id}/projects", {
          params: { path: { workspace_id: workspaceId, cloud_id: cloudId } },
          body: { project_ids: projectIds },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the projects");
      return data;
    },
    onSuccess: () =>
      void queries.invalidateQueries({ queryKey: jiraKey(workspaceId), exact: true }),
  });
}

/** The site's fields that can hold `role` (7.4), read live from Jira, suggested ones first. With
 * `projectKey`, that team-managed project's own fields are listed too. */
export function useJiraFields({
  workspaceId,
  cloudId,
  role,
  projectKey,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  cloudId: string;
  role: JiraFieldRole;
  projectKey: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: [...jiraKey(workspaceId), "fields", cloudId, role, projectKey] as const,
    enabled: Boolean(cloudId && projectKey),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/jira/sites/{cloud_id}/fields", {
          params: {
            path: { workspace_id: workspaceId, cloud_id: cloudId },
            query: { role, project: projectKey },
          },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the fields");
      return data.fields;
    },
    staleTime: 5 * 60_000,
  });
}

/** Replaces a picked project's field mapping (7.4): a field id per role, or `null`. */
export function usePutJiraProjectFields({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async ({
      cloudId,
      projectKey,
      fields,
    }: {
      cloudId: string;
      projectKey: string;
      fields: Record<JiraFieldRole, string | null>;
    }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT(
          "/workspaces/{workspace_id}/jira/sites/{cloud_id}/projects/{project_key}/fields",
          {
            params: {
              path: { workspace_id: workspaceId, cloud_id: cloudId, project_key: projectKey },
            },
            body: fields,
          },
        ),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the fields");
      return data;
    },
    onSuccess: () =>
      void queries.invalidateQueries({ queryKey: jiraKey(workspaceId), exact: true }),
  });
}

/** The workspace's Jira trigger rules (7.3), oldest first, each with the last thing it did. */
export function useJiraTriggers({
  workspaceId,
  baseUrl = apiBaseUrl(),
  enabled = true,
}: {
  workspaceId: string;
  baseUrl?: string;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: jiraTriggersKey(workspaceId),
    enabled,
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/jira/triggers", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the triggers");
      return data.triggers;
    },
  });
}

/** A rule's changes reach the site's webhook on Jira, which the connection lists: both reload. */
function useTriggerChanged(workspaceId: string) {
  const queries = useQueryClient();
  return () => {
    void queries.invalidateQueries({ queryKey: jiraTriggersKey(workspaceId) });
    void queries.invalidateQueries({ queryKey: jiraKey(workspaceId), exact: true });
  };
}

export function useCreateJiraTrigger({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const changed = useTriggerChanged(workspaceId);
  return useMutation({
    mutationFn: async (rule: JiraTriggerIn) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).POST("/workspaces/{workspace_id}/jira/triggers", {
          params: { path: { workspace_id: workspaceId } },
          body: rule,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the trigger");
      return data;
    },
    onSuccess: changed,
  });
}

export function usePatchJiraTrigger({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const changed = useTriggerChanged(workspaceId);
  return useMutation({
    mutationFn: async ({ triggerId, patch }: { triggerId: string; patch: JiraTriggerPatch }) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PATCH("/workspaces/{workspace_id}/jira/triggers/{trigger_id}", {
          params: { path: { workspace_id: workspaceId, trigger_id: triggerId } },
          body: patch,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not change the trigger");
      return data;
    },
    onSuccess: changed,
  });
}

export function useDeleteJiraTrigger({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const changed = useTriggerChanged(workspaceId);
  return useMutation({
    mutationFn: async (triggerId: string) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).DELETE("/workspaces/{workspace_id}/jira/triggers/{trigger_id}", {
          params: { path: { workspace_id: workspaceId, trigger_id: triggerId } },
        }),
      );
      if (!response.ok && response.status !== 404) {
        throw new ApiError(response.status, error, "Could not delete the trigger");
      }
    },
    onSuccess: changed,
  });
}

/** A project's status names, read live from Jira, for a rule's "moves to" field. */
export function useJiraStatuses({
  workspaceId,
  cloudId,
  projectKey,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  cloudId: string;
  projectKey: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: [...jiraKey(workspaceId), "statuses", cloudId, projectKey] as const,
    enabled: Boolean(cloudId && projectKey),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET(
          "/workspaces/{workspace_id}/jira/sites/{cloud_id}/projects/{project_key}/statuses",
          {
            params: {
              path: { workspace_id: workspaceId, cloud_id: cloudId, project_key: projectKey },
            },
          },
        ),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the statuses");
      return data.statuses;
    },
    staleTime: 5 * 60_000,
  });
}

export type RunRecordSetting = components["schemas"]["RunRecordSetting"];

export const runRecordKey = (workspaceId: string) => ["run-record", workspaceId] as const;

/** Whether the workspace's runs write a record into the repo, and whether it holds prompts
 * (14.5). */
export function useRunRecordSetting({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: runRecordKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/run-record", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data)
        throw new ApiError(response.status, error, "Could not load the run record setting");
      return data;
    },
  });
}

/** Replaces the workspace's run record setting. */
export function useSaveRunRecordSetting({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async (setting: RunRecordSetting) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT("/workspaces/{workspace_id}/run-record", {
          params: { path: { workspace_id: workspaceId } },
          body: setting,
        }),
      );
      if (!data)
        throw new ApiError(response.status, error, "Could not save the run record setting");
      return data;
    },
    onSuccess: (setting) => queries.setQueryData(runRecordKey(workspaceId), setting),
  });
}

export type AgentRules = components["schemas"]["AgentRules"];

export const agentRulesKey = (workspaceId: string) => ["agent-rules", workspaceId] as const;

/** The workspace's rules, told to every agent of its runs (15.1). */
export function useAgentRules({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  return useQuery({
    queryKey: agentRulesKey(workspaceId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/workspaces/{workspace_id}/agent-rules", {
          params: { path: { workspace_id: workspaceId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the workspace rules");
      return data;
    },
  });
}

/** Replaces the workspace's rules; blank text unsets them. */
export function useSaveAgentRules({
  workspaceId,
  baseUrl = apiBaseUrl(),
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: async (rules: AgentRules) => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).PUT("/workspaces/{workspace_id}/agent-rules", {
          params: { path: { workspace_id: workspaceId } },
          body: rules,
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not save the workspace rules");
      return data;
    },
    onSuccess: (rules) => queries.setQueryData(agentRulesKey(workspaceId), rules),
  });
}

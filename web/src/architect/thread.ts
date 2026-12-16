"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/schema";

import { DRAFT_POLL_MS, draftKey, draftsKey, isLive, type Draft } from "./api";

/** `assisted`: the Architect proposes changes. `manual` (9.7): it only reviews and suggests. */
export type ThreadMode = "assisted" | "manual";

/** A conversation with the Architect about one workflow (9.5): its turns, oldest first. */
export type Thread = components["schemas"]["ThreadView"];
export type ThreadRow = components["schemas"]["ThreadRow"];
export type Decision = components["schemas"]["DecisionView"];
export type DecisionBody = components["schemas"]["DecisionIn"];
export type GraphOpJson = Record<string, unknown>;

export function threadKey(workspaceId: string, threadId: string) {
  return ["workspace", workspaceId, "architect-thread", threadId] as const;
}

export function threadsKey(workspaceId: string, workflowId: string) {
  return ["workspace", workspaceId, "architect-threads", workflowId] as const;
}

/** Fetch errors become "Could not reach the API." instead of the browser's TypeError. */
async function call<T>(request: () => Promise<T>): Promise<T> {
  try {
    return await request();
  } catch (err) {
    throw err instanceof TypeError ? new Error("Could not reach the API.") : err;
  }
}

/** Whether the thread's last turn is still the Architect's to do. */
export function hasLiveTurn(thread: Thread | null | undefined): boolean {
  const last = thread?.turns.at(-1);
  return last !== undefined && isLive(last.status);
}

/** `GET /architect/threads?workflow_id=`: the workflow's conversations, newest first. */
export function useThreads(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: threadsKey(workspaceId, workflowId),
    queryFn: async () => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/architect/threads", {
          params: { query: { workspace_id: workspaceId, workflow_id: workflowId } },
        }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not load the conversations");
      return data.items;
    },
  });
}

/** `GET /architect/threads/{id}`, read again every `DRAFT_POLL_MS` while its last turn is queued
 * or running. `null` when there is no such thread in the workspace. */
export function useThread(workspaceId: string, threadId: string | null, baseUrl = apiBaseUrl()) {
  return useQuery({
    queryKey: threadKey(workspaceId, threadId ?? "none"),
    enabled: threadId !== null,
    queryFn: async (): Promise<Thread | null> => {
      const { data, error, response } = await call(() =>
        createApiClient(baseUrl).GET("/architect/threads/{thread_id}", {
          params: { path: { thread_id: threadId! }, query: { workspace_id: workspaceId } },
        }),
      );
      if (response.status === 404) return null;
      if (!data) throw new ApiError(response.status, error, "Could not load the conversation");
      return data;
    },
    refetchInterval: (query) => (hasLiveTurn(query.state.data) ? DRAFT_POLL_MS : false),
  });
}

/** What a turn starts from: the version on the canvas and its unsaved edits, as ops. */
export interface TurnBase {
  baseVersion: number;
  pendingOps: GraphOpJson[];
}

/** Where a message goes: on the thread (after its last turn), or into a new thread. */
export type AskTarget =
  | { kind: "thread"; lastTurnId: string }
  | {
      kind: "new";
      repo: string;
      mode?: ThreadMode;
      provider?: "claude" | "copilot";
      copilotConnectionId?: string;
    };

export interface Ask {
  message: string;
  base: TurnBase;
  target: AskTarget;
  /** A Markdown file attached to this message (9.11); the latest one stays in effect. */
  goalFile?: components["schemas"]["MessageIn"]["goal_file"];
}

/** `POST /architect/drafts/{id}/messages` or `POST /architect/threads`. A refusal is an `ApiError`
 * carrying the API's `code` (`turn_in_progress`, `pending_ops_invalid`, …). */
export function useAsk(workspaceId: string, workflowId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ message, base, target, goalFile }: Ask): Promise<Draft> => {
      const client = createApiClient(baseUrl);
      const turnBase = {
        workflow_id: workflowId,
        base_version: base.baseVersion,
        pending_ops: base.pendingOps.length > 0 ? base.pendingOps : null,
      } as components["schemas"]["TurnBaseIn"];
      const query = { workspace_id: workspaceId };
      const { data, error, response } = await call(() =>
        target.kind === "thread"
          ? client.POST("/architect/drafts/{draft_id}/messages", {
              params: { path: { draft_id: target.lastTurnId }, query },
              body: { message, base: turnBase, ...(goalFile ? { goal_file: goalFile } : {}) },
            })
          : client.POST("/architect/threads", {
              params: { query },
              body: {
                message,
                base: turnBase,
                ...(goalFile ? { goal_file: goalFile } : {}),
                workflow_id: workflowId,
                repo: target.repo,
                mode: target.mode ?? "assisted",
                provider: target.provider ?? null,
                copilot_connection_id: target.copilotConnectionId ?? null,
              },
            }),
      );
      if (!data) throw new ApiError(response.status, error, "Could not send the message");
      return data;
    },
    onSuccess: (turn) => {
      queryClient.setQueryData(draftKey(workspaceId, turn.id), turn);
      void queryClient.invalidateQueries({ queryKey: threadKey(workspaceId, turn.thread_id) });
      void queryClient.invalidateQueries({ queryKey: threadsKey(workspaceId, workflowId) });
      void queryClient.invalidateQueries({ queryKey: draftsKey(workspaceId) });
    },
  });
}

/** `POST /architect/drafts/{id}/decision`: records what the person did with a proposal. */
export function useDecide(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ turn, decision }: { turn: Draft; decision: DecisionBody }) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).POST("/architect/drafts/{draft_id}/decision", {
          params: { path: { draft_id: turn.id }, query: { workspace_id: workspaceId } },
          body: decision,
        }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not record the decision");
      return turn;
    },
    onSettled: (_, __, { turn }) => {
      void queryClient.invalidateQueries({ queryKey: threadKey(workspaceId, turn.thread_id) });
      void queryClient.invalidateQueries({ queryKey: draftKey(workspaceId, turn.id) });
    },
  });
}

/** `POST /architect/drafts/{id}/cancel` for a turn, then the thread is read again. */
export function useStopTurn(workspaceId: string, baseUrl = apiBaseUrl()) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (turn: Draft) => {
      const { error, response } = await call(() =>
        createApiClient(baseUrl).POST("/architect/drafts/{draft_id}/cancel", {
          params: { path: { draft_id: turn.id }, query: { workspace_id: workspaceId } },
        }),
      );
      if (!response.ok) throw new ApiError(response.status, error, "Could not stop the turn");
      return turn;
    },
    onSettled: (_, __, turn) => {
      void queryClient.invalidateQueries({ queryKey: threadKey(workspaceId, turn.thread_id) });
    },
  });
}

/** A decision in words: "Accepted 2 of 3 changes", "Rejected". */
export function decisionText(decision: Pick<Decision, "outcome" | "changes">): string {
  if (decision.outcome === "rejected") return "Rejected";
  const taken = decision.changes.filter((c) => c.accepted).length;
  const total = decision.changes.length;
  return `Accepted ${taken} of ${total} ${total === 1 ? "change" : "changes"}`;
}

/** The ids of the changes a decision took, to find which edits of a saved canvas came from it. */
export function acceptedChangeIds(decision: Pick<Decision, "changes">): string[] {
  return decision.changes.filter((c) => c.accepted).map((c) => c.id);
}

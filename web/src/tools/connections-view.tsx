"use client";

import { CompassIcon, GlobeIcon, PlugIcon, PlusIcon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { RelativeTime } from "@/components/display";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { ConnectionCard } from "@/settings/connection-card";

import { useToolConnections, type ToolConnection } from "./api";
import { AddConnectionDialog } from "./add-connection-dialog";
import { ReplaceSecretDialog } from "./replace-secret-dialog";

/** What the connection sends: "No authentication", "Bearer token" or "Header X-Api-Key". */
export function authLabel(c: Pick<ToolConnection, "auth" | "header_name">): string {
  if (c.auth === "none") return "No authentication";
  if (c.auth === "bearer") return "Bearer token";
  return `Header ${c.header_name ?? ""}`.trim();
}

/** Whether the connection needs a secret it does not have yet. */
export const needsSecret = (c: ToolConnection) => c.auth !== "none" && !c.has_secret;

function Card({
  connection,
  onReplace,
}: {
  connection: ToolConnection;
  onReplace: (connectionId: string) => void;
}) {
  const missing = needsSecret(connection);
  return (
    <ConnectionCard
      icon={connection.kind === "mcp" ? PlugIcon : GlobeIcon}
      title={connection.name}
      purpose={
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span>{connection.kind === "mcp" ? "MCP" : "HTTP"}</span>
          <span aria-hidden="true">·</span>
          <span className="font-mono">{connection.connection_id}</span>
        </span>
      }
      status={missing ? "attention" : undefined}
      detail={
        <span className="flex flex-col gap-0.5">
          <span className="min-w-0 truncate font-mono" title={connection.base_url}>
            {connection.base_url}
          </span>
          <span>
            {authLabel(connection)}
            {connection.auth === "none" ? null : missing ? (
              <>
                {" · "}
                <span data-testid="secret-state">Needs a secret</span>
              </>
            ) : (
              <>
                {" · "}
                <span data-testid="secret-state">
                  Secret set · <span className="font-mono">…{connection.key_hint}</span>
                </span>
              </>
            )}
            {" · updated "}
            <RelativeTime iso={connection.updated_at} />
          </span>
        </span>
      }
      actions={
        <>
          {connection.kind === "mcp" ? (
            <Button asChild variant="outline">
              <Link
                href={`/tools/connections/${encodeURIComponent(connection.connection_id)}`}
                aria-label={`Explore ${connection.name}`}
              >
                <CompassIcon aria-hidden="true" data-icon="inline-start" />
                Explore
              </Link>
            </Button>
          ) : null}
          {connection.auth !== "none" ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => onReplace(connection.connection_id)}
              aria-label={`Replace secret of ${connection.name}`}
            >
              Replace secret
            </Button>
          ) : null}
        </>
      }
      testId={`connection-${connection.connection_id}`}
    />
  );
}

/** The workspace's tool connections as cards, with the "Add connection" and "Replace secret"
 * dialogs. The page's "Add connection" action comes in as `adding`. */
export function ConnectionsView({
  workspaceId,
  baseUrl,
  adding,
  onAddingChange,
}: {
  workspaceId: string;
  baseUrl?: string;
  adding: boolean;
  onAddingChange: (open: boolean) => void;
}) {
  const connections = useToolConnections(workspaceId, baseUrl);
  const [replacing, setReplacing] = useState<string | null>(null);
  const items = connections.data ?? [];

  return (
    <>
      {connections.isPending ? (
        <LoadingState rows={3} label="Loading connections…" />
      ) : connections.isError ? (
        <ErrorState
          message={connections.error.message}
          onRetry={() => void connections.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          icon={PlugIcon}
          message="No connections yet."
          description="A connection is the server your tools call, with the secret they send."
          action={
            <Button type="button" onClick={() => onAddingChange(true)}>
              <PlusIcon aria-hidden="true" data-icon="inline-start" />
              Add connection
            </Button>
          }
        />
      ) : (
        <ul aria-label="Connections" className="flex flex-col gap-3">
          {items.map((connection) => (
            <li key={connection.connection_id}>
              <Card connection={connection} onReplace={setReplacing} />
            </li>
          ))}
        </ul>
      )}
      <AddConnectionDialog
        open={adding}
        onOpenChange={onAddingChange}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
      />
      <ReplaceSecretDialog
        connectionId={replacing}
        onClose={() => setReplacing(null)}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
      />
    </>
  );
}

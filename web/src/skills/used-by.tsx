"use client";

import { WorkflowIcon } from "lucide-react";
import Link from "next/link";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Card } from "@/components/ui/card";

import { useSkillUses } from "./api";

/** The workflows whose latest version attaches the skill (15.6), each with its nodes and the
 * version each pins. */
export function UsedBy({
  workspaceId,
  baseUrl,
  skillId,
  published,
}: {
  workspaceId: string;
  baseUrl?: string;
  skillId: string;
  /** The highest published version, if any: a lower pin has a newer one available. */
  published: number | null;
}) {
  const uses = useSkillUses(workspaceId, skillId, baseUrl);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {uses.isPending ? (
        <LoadingState label="Loading the workflows…" />
      ) : uses.isError ? (
        <ErrorState message={uses.error.message} onRetry={() => void uses.refetch()} />
      ) : uses.data.length === 0 ? (
        <EmptyState
          icon={WorkflowIcon}
          message="No workflow attaches this skill."
          description="Attach it to an agent from the builder's side panel."
        />
      ) : (
        <ul aria-label="Workflows that use it" className="flex flex-col gap-2">
          {uses.data.map((use) => (
            <li key={use.workflow_id}>
              <Card size="sm" className="gap-2 px-3" data-workflow-id={use.workflow_id}>
                <span className="flex flex-wrap items-baseline gap-x-2">
                  <Link
                    href={`/workflows/${encodeURIComponent(use.workflow_id)}`}
                    className="text-meta font-medium text-foreground hover:underline"
                  >
                    {use.name}
                  </Link>
                  <span className="font-mono text-caption break-all text-foreground-secondary">
                    {use.workflow_id} · version {use.latest_version}
                  </span>
                </span>
                <ul aria-label={`Steps of ${use.name}`} className="flex flex-col gap-1">
                  {use.nodes.map((node) => (
                    <li
                      key={node.node_id}
                      className="flex flex-wrap items-baseline gap-x-2 text-meta text-foreground-secondary"
                    >
                      <Link
                        href={`/workflows/${encodeURIComponent(use.workflow_id)}?node=${encodeURIComponent(node.node_id)}`}
                        className="font-mono break-all text-foreground hover:underline"
                      >
                        {node.node_id}
                      </Link>
                      <span className="tabular-nums">v{node.version} pinned</span>
                      {published !== null && node.version < published ? (
                        <span className="tabular-nums">v{published} available</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </Card>
            </li>
          ))}
        </ul>
      )}
      <p className="text-caption text-muted-foreground">
        Only the latest version of each workflow is counted; older versions are not.
      </p>
    </div>
  );
}

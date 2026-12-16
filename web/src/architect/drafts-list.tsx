"use client";

import Link from "next/link";

import { Money, RelativeTime } from "@/components/display";
import { ErrorState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Card } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useNow } from "@/runs/use-now";

import { useDrafts, type DraftRow } from "./api";
import { badgeOfDraft } from "./status";

function draftHref(draft: DraftRow): string {
  return `/workflows/drafts/${encodeURIComponent(draft.id)}`;
}

function Goal({ draft }: { draft: DraftRow }) {
  return (
    <span className="flex min-w-0 flex-col">
      <Link
        href={draftHref(draft)}
        className="line-clamp-2 font-medium break-words hover:underline"
      >
        {draft.goal.trim() || (draft.goal_file ? `From ${draft.goal_file.name}` : draft.goal)}
      </Link>
      {draft.accepted_workflow_id ? (
        <span className="text-caption text-foreground-secondary">
          Became{" "}
          <Link
            href={`/workflows/${encodeURIComponent(draft.accepted_workflow_id)}`}
            className="font-mono text-foreground underline"
          >
            {draft.accepted_workflow_id}
          </Link>
        </span>
      ) : null}
    </span>
  );
}

function Status({ draft }: { draft: DraftRow }) {
  const badge = badgeOfDraft(draft);
  return <StatusBadge status={badge.status} label={badge.label} />;
}

function Cost({ draft }: { draft: DraftRow }) {
  return draft.cost_usd === null ? "—" : <Money usd={draft.cost_usd} />;
}

/**
 * The workspace's drafts of the Architect (9.4), newest first: a table from `md`, cards below.
 * Nothing is shown while there are none, or while they load: the Workflows page has its own
 * states. A failed load says so, with Retry.
 */
export function DraftsList({ workspaceId, baseUrl }: { workspaceId: string; baseUrl?: string }) {
  const drafts = useDrafts(workspaceId, baseUrl);
  const items = drafts.data ?? [];
  const now = useNow(60_000, items.length > 0);
  if (drafts.isError) {
    return <ErrorState message={drafts.error.message} onRetry={() => void drafts.refetch()} />;
  }
  if (items.length === 0) return null;
  return (
    <section aria-labelledby="drafts-heading" className="flex flex-col gap-3">
      <h2 id="drafts-heading" className="text-section font-semibold">
        Drafts
      </h2>
      <div className="hidden md:block">
        <Table aria-label="Drafts">
          <TableHeader>
            <TableRow>
              <TableHead>Goal</TableHead>
              <TableHead className="w-56">Repository</TableHead>
              <TableHead className="w-32">Status</TableHead>
              <TableHead className="w-24">Cost</TableHead>
              <TableHead className="w-32">Asked</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((draft) => (
              <TableRow key={draft.id} data-draft-id={draft.id}>
                <TableCell className="max-w-0 whitespace-normal">
                  <Goal draft={draft} />
                </TableCell>
                <TableCell className="max-w-56 truncate font-mono text-caption text-foreground-secondary">
                  {draft.repo}
                </TableCell>
                <TableCell>
                  <Status draft={draft} />
                </TableCell>
                <TableCell className="text-foreground-secondary">
                  <Cost draft={draft} />
                </TableCell>
                <TableCell className="text-foreground-secondary">
                  <RelativeTime iso={draft.created_at} now={now} focusable={false} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul aria-label="Drafts" className="flex flex-col gap-2 md:hidden">
        {items.map((draft) => (
          <li key={draft.id}>
            <Card size="sm" data-draft-id={draft.id} className="gap-1.5 px-3">
              <Goal draft={draft} />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-foreground-secondary">
                <Status draft={draft} />
                <span className="max-w-full truncate font-mono">{draft.repo}</span>
                <Cost draft={draft} />
                <RelativeTime iso={draft.created_at} now={now} focusable={false} />
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </section>
  );
}

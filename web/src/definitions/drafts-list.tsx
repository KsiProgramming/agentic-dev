"use client";

import Link from "next/link";

import { Money, RelativeTime } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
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

import { useDefinitions, type DefinitionSummary } from "./api";
import { badgeOfDefinition, draftHref } from "./status";

function Name({ draft }: { draft: DefinitionSummary }) {
  return (
    <span className="flex min-w-0 flex-col">
      <Link
        href={draftHref(draft.kind, draft.id)}
        className="font-mono text-meta break-all text-foreground hover:underline"
      >
        {draft.name}
      </Link>
      {draft.items.length > 0 ? (
        <span className="line-clamp-2 text-caption break-all text-foreground-secondary">
          {draft.items.join(", ")}
        </span>
      ) : null}
    </span>
  );
}

function Status({ draft }: { draft: DefinitionSummary }) {
  const badge = badgeOfDefinition(draft.status, draft.failure);
  return <StatusBadge status={badge.status} label={badge.label} />;
}

function Saved({ draft }: { draft: DefinitionSummary }) {
  return draft.items.length === 0 ? (
    "—"
  ) : (
    <span className="tabular-nums">
      {draft.saved} of {draft.items.length}
    </span>
  );
}

function Cost({ draft }: { draft: DefinitionSummary }) {
  if (draft.cost_usd === null || draft.cost_usd === undefined) return "—";
  return (
    <Money
      focusable={false}
      usage={{
        inputTokens: 0,
        outputTokens: 0,
        cacheReadTokens: 0,
        cacheWriteTokens: 0,
        estimatedUsd: draft.cost_usd,
        costComplete: draft.cost_complete,
        unpricedModels: [],
        aiCredits: 0,
      }}
    />
  );
}

/** "Drafted from files" (15.5): the latest five drafts of a kind, under the page's own list.
 * Like the Architect's drafts, nothing is shown while there are none. */
export function DefinitionDraftsList({
  workspaceId,
  baseUrl,
  kind,
}: {
  workspaceId: string;
  baseUrl?: string;
  kind: "tool" | "skill";
}) {
  const drafts = useDefinitions(workspaceId, kind, 5, baseUrl);
  const items = drafts.data ?? [];
  const now = useNow(60_000, items.length > 0);
  if (drafts.isPending) return <LoadingState rows={2} label="Loading the drafts…" />;
  if (drafts.isError) {
    return <ErrorState message={drafts.error.message} onRetry={() => void drafts.refetch()} />;
  }
  if (items.length === 0) return null;
  return (
    <section aria-labelledby="definition-drafts-heading" className="flex flex-col gap-3">
      <h2 id="definition-drafts-heading" className="text-section font-semibold">
        Drafted from files
      </h2>
      <div className="hidden md:block">
        <Table aria-label="Drafted from files">
          <TableHeader>
            <TableRow>
              <TableHead>File</TableHead>
              <TableHead className="w-40">Status</TableHead>
              <TableHead className="w-24">Saved</TableHead>
              <TableHead className="w-24">Cost</TableHead>
              <TableHead className="w-32">Asked</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((draft) => (
              <TableRow key={draft.id} data-draft-id={draft.id}>
                <TableCell className="max-w-0 whitespace-normal">
                  <Name draft={draft} />
                </TableCell>
                <TableCell>
                  <Status draft={draft} />
                </TableCell>
                <TableCell className="text-foreground-secondary">
                  <Saved draft={draft} />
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
      <ul aria-label="Drafted from files" className="flex flex-col gap-2 md:hidden">
        {items.map((draft) => (
          <li key={draft.id}>
            <Card size="sm" data-draft-id={draft.id} className="gap-1.5 px-3">
              <Name draft={draft} />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-foreground-secondary">
                <Status draft={draft} />
                <span>
                  Saved <Saved draft={draft} />
                </span>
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

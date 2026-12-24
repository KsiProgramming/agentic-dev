"use client";

import { MessageSquareIcon } from "lucide-react";
import Link from "next/link";

import { RelativeTime } from "@/components/display";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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

import { usePrompts, type PromptSummary } from "./api";
import { promptHref } from "./links";

/** The workspace's team prompts (15.9), as the Tools page's "Prompts" tab. */
export function PromptsSection({
  workspaceId,
  baseUrl,
}: {
  workspaceId: string;
  baseUrl?: string;
}) {
  const prompts = usePrompts(workspaceId, baseUrl);
  const items = prompts.data ?? [];
  const now = useNow(60_000, items.length > 0);
  if (prompts.isPending) return <LoadingState rows={4} label="Loading team prompts…" />;
  if (prompts.isError) {
    return <ErrorState message={prompts.error.message} onRetry={() => void prompts.refetch()} />;
  }
  if (items.length === 0) {
    return (
      <EmptyState
        icon={MessageSquareIcon}
        message="No team prompts yet."
        description="Explore an MCP server, choose one of its prompts and publish it as a team prompt."
        action={
          <Button asChild variant="outline">
            <Link href="/tools?tab=connections">Go to connections</Link>
          </Button>
        }
      />
    );
  }
  return <PromptsList prompts={items} now={now} />;
}

function Published({ prompt }: { prompt: PromptSummary }) {
  return prompt.published_version === null ? (
    <Badge variant="outline" className="text-foreground">
      Draft
    </Badge>
  ) : (
    <span className="text-foreground-secondary">
      Published <span className="tabular-nums">v{prompt.published_version}</span>
    </span>
  );
}

function PromptLink({ prompt }: { prompt: PromptSummary }) {
  return (
    <Link
      href={promptHref(prompt.id)}
      className="min-w-0 truncate font-mono text-meta text-foreground hover:underline"
    >
      {prompt.id}
    </Link>
  );
}

function Source({ prompt }: { prompt: PromptSummary }) {
  return (
    <span className="min-w-0 font-mono text-caption break-all text-foreground-secondary">
      {prompt.source.connection} · {prompt.source.prompt}
    </span>
  );
}

function Description({ prompt }: { prompt: PromptSummary }) {
  return (
    <span className="line-clamp-2 text-meta break-words text-foreground-secondary">
      {prompt.description}
    </span>
  );
}

/** A table from `md`, cards below. */
function PromptsList({ prompts, now }: { prompts: PromptSummary[]; now?: number }) {
  return (
    <>
      <div className="hidden md:block">
        <Table aria-label="Team prompts">
          <TableHeader>
            <TableRow>
              <TableHead className="w-56">Prompt</TableHead>
              <TableHead>Description</TableHead>
              <TableHead className="w-24">Latest</TableHead>
              <TableHead className="w-36">Published</TableHead>
              <TableHead className="w-56">Captured from</TableHead>
              <TableHead className="w-28">Updated</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {prompts.map((prompt) => (
              <TableRow key={prompt.id} data-prompt-id={prompt.id}>
                <TableCell>
                  <PromptLink prompt={prompt} />
                </TableCell>
                <TableCell className="max-w-0 whitespace-normal">
                  <Description prompt={prompt} />
                </TableCell>
                <TableCell className="text-foreground-secondary tabular-nums">
                  v{prompt.latest_version}
                </TableCell>
                <TableCell>
                  <Published prompt={prompt} />
                </TableCell>
                <TableCell className="whitespace-normal">
                  <Source prompt={prompt} />
                </TableCell>
                <TableCell className="text-foreground-secondary">
                  <RelativeTime iso={prompt.updated_at} now={now} focusable={false} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ul aria-label="Team prompts" className="flex flex-col gap-2 md:hidden">
        {prompts.map((prompt) => (
          <li key={prompt.id}>
            <Card size="sm" data-prompt-id={prompt.id} className="gap-2 px-3">
              <span className="flex min-w-0 items-center gap-2">
                <MessageSquareIcon
                  aria-hidden="true"
                  className="size-4 shrink-0 text-foreground-secondary"
                />
                <PromptLink prompt={prompt} />
              </span>
              <Description prompt={prompt} />
              <Source prompt={prompt} />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-foreground-secondary">
                <span className="tabular-nums">Latest v{prompt.latest_version}</span>
                <Published prompt={prompt} />
                <RelativeTime iso={prompt.updated_at} now={now} focusable={false} />
              </div>
            </Card>
          </li>
        ))}
      </ul>
    </>
  );
}

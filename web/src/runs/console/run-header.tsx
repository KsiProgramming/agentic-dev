"use client";

import {
  DownloadIcon,
  EllipsisIcon,
  GitBranchIcon,
  GitPullRequestIcon,
  LinkIcon,
  MessagesSquareIcon,
  WorkflowIcon,
} from "lucide-react";
import Link from "next/link";
import { createElement, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { IdChip, RelativeTime, shortId } from "@/components/display";
import { PageHeader } from "@/components/page-header";
import { templateIcon } from "@/templates/icons";
import { StatusBadge, type RunStatus } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

import type { TokenUsage } from "../cost";
import { ProvidersFact, RunTrigger } from "../trigger";
import { repoLabel } from "../summaries";
import type { ReceivedRunEvent } from "../types";
import type { RunDetail } from "../use-run-detail";
import { runProfile } from "../use-repo-profile";
import { RepoProfileSheet } from "./repo-profile-sheet";
import { pullRequestNumber } from "./run-stats";

export interface HeaderFacts {
  status: { status: RunStatus; label: string };
  workflowName: string | null;
  startedAt: string | null;
  /** The run's duration: the time it worked. */
  activeMs: number | null;
  /** The time it was paused at gates, growing while `waitingLive`. */
  waitingMs: number;
  waitingLive: boolean;
  /** Start to end, for the start time's tooltip only. */
  wallClock: string | undefined;
  prUrl: string | null;
  usage: TokenUsage | null;
}

/** Saves the events the console received as `run-<id8>-events.json`, built in the browser. */
function downloadEvents(runId: string, events: ReceivedRunEvent[]) {
  // As the API logged them: without when this browser received them.
  const plain = events.map((event) => {
    const copy: Partial<ReceivedRunEvent> = { ...event };
    delete copy.receivedAt;
    return copy;
  });
  const blob = new Blob([JSON.stringify(plain, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `run-${shortId(runId)}-events.json`;
  link.click();
  URL.revokeObjectURL(url);
}

function copyLink() {
  void navigator.clipboard
    ?.writeText(window.location.href)
    .then(() => toast.success("Link copied"))
    .catch(() => toast.error("Could not copy the link"));
}

/** The run's other actions, in a "⋯" menu: Copy link, Download events. */
function RunMenu({ runId, events }: { runId: string; events: ReceivedRunEvent[] }) {
  // Not modal: a modal menu hides the rest of the page with `aria-hidden` while its links and
  // buttons stay focusable (axe: aria-hidden-focus).
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <Button type="button" variant="outline" size="icon-sm" aria-label="More actions">
          <EllipsisIcon aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={copyLink}>
          <LinkIcon aria-hidden="true" />
          Copy link
        </DropdownMenuItem>
        <DropdownMenuItem
          disabled={events.length === 0}
          onSelect={() => downloadEvents(runId, events)}
        >
          <DownloadIcon aria-hidden="true" />
          Download events
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/**
 * The run console's header: what ran, its status and id; where (repo › branch), who started it
 * and when; then the pull request as the primary action once opened, Rerun or Cancel, and "⋯".
 */
export function RunHeader({
  runId,
  run,
  facts,
  now,
  events,
  actions,
  onAsk,
}: {
  runId: string;
  run: RunDetail | null | undefined;
  facts: HeaderFacts;
  now: number;
  events: ReceivedRunEvent[];
  actions?: ReactNode;
  /** Opens "Ask about this run" (14.4). */
  onAsk?: () => void;
}) {
  const repo = run?.repo ?? null;
  const branch = run?.branch ?? repo?.ref ?? null;
  const [profileOpen, setProfileOpen] = useState(false);
  return (
    // The template's icon, as on its gallery card; a generic one for a run without a template.
    <PageHeader
      title={facts.workflowName ?? run?.workflow.name ?? "Run"}
      icon={createElement(templateIcon(run?.template_id))}
      aside={
        <>
          <span aria-live="polite">
            <StatusBadge
              data-testid="run-status"
              status={facts.status.status}
              label={facts.status.label}
            />
          </span>
          <IdChip id={runId} label="run id" />
        </>
      }
      description={
        <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-meta">
          {repo ? (
            <li className="flex min-w-0 items-center gap-1.5">
              <button
                type="button"
                aria-haspopup="dialog"
                title="Show the repository profile"
                aria-label={`Show the repository profile of ${repoLabel(repo.url)}`}
                onClick={() => setProfileOpen(true)}
                className="min-w-0 truncate rounded-sm font-mono underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
              >
                {repoLabel(repo.url)}
              </button>
              {run ? (
                <RepoProfileSheet
                  workspaceId={run.workspace_id}
                  profile={runProfile(events)}
                  open={profileOpen}
                  onOpenChange={setProfileOpen}
                />
              ) : null}
              {branch ? (
                <span className="flex min-w-0 items-center gap-1 font-mono">
                  <span aria-hidden="true" className="text-placeholder">
                    ›
                  </span>
                  <GitBranchIcon aria-hidden="true" className="size-3.5 shrink-0" />
                  <span className="truncate">{branch}</span>
                </span>
              ) : null}
            </li>
          ) : null}
          {run?.workflow.version != null ? (
            <li className="flex min-w-0 items-center gap-1.5">
              <WorkflowIcon aria-hidden="true" className="size-3.5 shrink-0" />
              <Link
                data-testid="workflow-version"
                href={`/workflows/${encodeURIComponent(run.workflow.id)}?version=${run.workflow.version}`}
                className="min-w-0 truncate rounded-sm underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span className="font-mono">{run.workflow.id}</span> · version{" "}
                {run.workflow.version}
              </Link>
            </li>
          ) : null}
          {run ? (
            <li className="flex min-w-0 items-center gap-1.5">
              <RunTrigger run={run} />
            </li>
          ) : null}
          {run?.copilot_login || run?.providers.includes("copilot") ? (
            <li className="flex min-w-0 items-center gap-1.5">
              <ProvidersFact run={run} />
            </li>
          ) : null}
          {facts.startedAt ? (
            <li className="flex min-w-0 items-center gap-1.5">
              <RelativeTime
                iso={facts.startedAt}
                now={now}
                prefix="Started "
                detail={facts.wallClock}
              />
            </li>
          ) : null}
        </ul>
      }
      actions={
        <>
          {facts.prUrl ? (
            <Button asChild size="sm">
              <a data-testid="pull-request" href={facts.prUrl} target="_blank" rel="noreferrer">
                <GitPullRequestIcon aria-hidden="true" data-icon="inline-start" />
                Pull request {pullRequestNumber(facts.prUrl)}
              </a>
            </Button>
          ) : null}
          {onAsk ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-label="Ask about this run"
              onClick={onAsk}
            >
              <MessagesSquareIcon aria-hidden="true" data-icon="inline-start" />
              <span className="max-sm:sr-only">Ask about this run</span>
            </Button>
          ) : null}
          {actions}
          <RunMenu runId={runId} events={events} />
        </>
      }
    />
  );
}

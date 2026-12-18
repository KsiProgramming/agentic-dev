"use client";

import { GitCommitHorizontalIcon } from "lucide-react";
import Link from "next/link";

import { IdChip } from "@/components/display";

import { commitView, type SavedCommit } from "../commit-trailers";

/**
 * The commits of a saved branch version with what their trailers say (14.1): the SHA, the subject,
 * the step that made it (linking to that step), the run it came from when that is another run
 * (a rerun from a step carries the original's commits over), and, folded away, the trailers as
 * git holds them. A subject is agent output: shown as text, never as HTML.
 *
 * Its loading and error states are the changes sheet's, which fetch it with the files; here
 * there is only the empty one (a version saved before 14.1 has no commits recorded).
 */
export function CommitsList({ commits, runId }: { commits: SavedCommit[] | null; runId: string }) {
  return (
    <section aria-label="Commits" data-testid="commits-list" className="flex flex-col gap-1">
      <h3 className="text-caption font-medium text-muted-foreground">Commits</h3>
      {!commits || commits.length === 0 ? (
        <p className="flex items-center gap-2 text-meta text-foreground-secondary">
          <GitCommitHorizontalIcon aria-hidden="true" className="size-4 text-muted-foreground" />
          No commits saved for this version.
        </p>
      ) : (
        <ul className="flex flex-col divide-y divide-divider rounded-md border">
          {commits.map((commit) => (
            <CommitRow key={commit.sha} commit={commit} runId={runId} />
          ))}
        </ul>
      )}
    </section>
  );
}

function CommitRow({ commit, runId }: { commit: SavedCommit; runId: string }) {
  const view = commitView(commit, runId);
  // A task writer's key is `<orchestrator>.<task>`: its step is the orchestrator.
  const step = view.node?.split(".")[0];
  return (
    <li className="flex flex-col gap-1 px-3 py-2">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-meta">
        <IdChip id={view.sha} label="commit" />
        <span className="min-w-0 break-words text-foreground">{view.subject}</span>
      </div>
      <p className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-caption text-foreground-secondary">
        {view.node && step ? (
          <Link
            href={`/runs/${runId}?step=${encodeURIComponent(step)}`}
            className="inline-flex min-h-6 items-center rounded-sm font-mono text-foreground hover:underline focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
          >
            {view.node}
          </Link>
        ) : null}
        {view.editedAtGate ? <span>Edited at the gate</span> : null}
        {view.fromRun ? (
          <span className="flex items-center gap-1">
            from run <IdChip id={view.fromRun} label="run" href={`/runs/${view.fromRun}`} />
          </span>
        ) : null}
      </p>
      {view.trailers.length > 0 ? (
        <details className="text-caption text-foreground-secondary">
          <summary className="inline-flex min-h-6 w-fit cursor-pointer items-center rounded-sm focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none">
            Trailers
          </summary>
          <pre
            tabIndex={0}
            role="region"
            aria-label="Commit trailers"
            className="mt-1 overflow-x-auto font-mono text-caption text-foreground-secondary"
          >
            {view.trailers.map((t) => `${t.key}: ${t.value}`).join("\n")}
          </pre>
        </details>
      ) : null}
    </li>
  );
}

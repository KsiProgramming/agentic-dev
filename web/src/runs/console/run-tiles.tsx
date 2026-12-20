"use client";

import Link from "next/link";
import { useState } from "react";

import {
  Duration,
  Money,
  Percent,
  StatStrip,
  StatTile,
  TokenCount,
  WaitingTime,
} from "@/components/display";

import type { components } from "@/api/schema";
import { formatCount } from "@/runs/cost";
import { ValueTooltip } from "@/components/display/value-tooltip";

import { ArtifactSheet, artifactFacts } from "../artifacts/artifact-cards";
import type { ArtifactVersion } from "../artifacts/artifacts";
import { versionOf } from "../artifacts/artifacts-view";
import { useRunArtifacts } from "../artifacts/use-run-artifacts";
import type { CreatedRepo } from "../timeline";
import type { HeaderFacts } from "./run-header";
import { pullRequestNumber, type StepsProgress } from "./run-stats";

/** What the run produced: its pull request, else the repo it created, else the artifact it wrote
 * last (a report-only run's result), which opens in its sheet. Never an empty tile
 * (design-language.md → Content rules). */
function Output({
  prUrl,
  createdRepo,
  runId,
  written,
  baseUrl,
}: {
  prUrl: string | null;
  createdRepo: CreatedRepo | null;
  runId: string;
  written: number;
  baseUrl?: string;
}) {
  const artifacts = useRunArtifacts(runId, written, baseUrl);
  const [open, setOpen] = useState<ArtifactVersion | null>(null);
  if (prUrl) {
    return (
      <StatTile
        label="Output"
        value={
          <a
            href={prUrl}
            target="_blank"
            rel="noreferrer"
            className="text-foreground underline-offset-4 hover:underline"
          >
            PR {pullRequestNumber(prUrl)}
          </a>
        }
        secondary="Opened"
      />
    );
  }
  if (createdRepo) {
    return (
      <StatTile
        label="Output"
        value={<span className="font-mono text-section">{createdRepo.fullName}</span>}
        secondary="Repo created"
      />
    );
  }
  const last = [...(Array.isArray(artifacts.data) ? artifacts.data : [])].sort((a, b) =>
    b.created_at.localeCompare(a.created_at),
  )[0];
  if (last) {
    const version = versionOf(last);
    return (
      <>
        <StatTile
          label="Output"
          value={
            <button
              type="button"
              data-testid="run-output-artifact"
              onClick={() => setOpen(version)}
              className="max-w-full truncate rounded-sm font-mono text-section underline-offset-4 hover:underline"
            >
              {last.name}
            </button>
          }
          secondary={artifactFacts(version)}
        />
        <ArtifactSheet
          runId={runId}
          artifact={open}
          onClose={() => setOpen(null)}
          baseUrl={baseUrl}
        />
      </>
    );
  }
  return (
    <StatTile
      label="Output"
      value={<span className="text-placeholder">None</span>}
      secondary="This run wrote nothing yet"
    />
  );
}

export type EditCounts = components["schemas"]["EditCountsOut"];

/** The share of the agent's lines people changed at the run's approved gates (14.3), with the
 * lines under it and the way they were counted in a tooltip. It links to the workflow's history.
 * Absent until a counted approval: never an empty tile (design-language.md → Content rules). */
export function EditedTile({ counts, href }: { counts: EditCounts; href: string | null }) {
  if (counts.share === null) return null;
  const lines = counts.agent + counts.added;
  const files = counts.files;
  const percent = <Percent value={counts.share} data-testid="run-edited" />;
  return (
    <StatTile
      label="Edited"
      value={
        <ValueTooltip
          content={
            <>
              <span>
                Lines a person rewrote, removed or added at approval, out of the lines the agent
                wrote and those added.
              </span>
              {counts.diff_fallback ? <span>Counted from the diff for some files.</span> : null}
            </>
          }
        >
          {href ? (
            <Link
              href={href}
              className="rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              {percent}
            </Link>
          ) : (
            <span tabIndex={0}>{percent}</span>
          )}
        </ValueTooltip>
      }
      secondary={`${formatCount(counts.edited + counts.added)} of ${formatCount(lines)} lines · ${formatCount(files)} ${files === 1 ? "file" : "files"}`}
    />
  );
}

function stepsLine(progress: StepsProgress): string | undefined {
  const parts = [];
  if (progress.running > 0) parts.push(`${progress.running} running`);
  if (progress.failed > 0) parts.push(`${progress.failed} failed`);
  return parts.length > 0 ? parts.join(" · ") : undefined;
}

/** The run in five figures (six with the share edited, 14.3) under the header, as one strip: active time (and time waited), cost
 * (against the budget), tokens, steps done and what it produced. A run that called no model
 * says so instead of showing "—". */
export function RunTiles({
  facts,
  budget,
  progress,
  createdRepo,
  runId,
  written,
  noModelCalls,
  protectedAttempts = 0,
  breakerTrips = 0,
  editCounts = null,
  editHistoryHref = null,
  baseUrl,
}: {
  facts: HeaderFacts;
  budget: number | null;
  progress: StepsProgress | null;
  createdRepo: CreatedRepo | null;
  runId: string;
  /** How many `artifact_written` events the page has, so the Output tile follows the run. */
  written: number;
  noModelCalls: boolean;
  /** How many times a writer tried to change a protected path (13.5); the tile shows above 0. */
  protectedAttempts?: number;
  /** How many times a circuit breaker paused the run (13.7); the tile shows above 0. */
  breakerTrips?: number;
  /** The run's share-edited totals (14.3); the tile shows once it has a share. */
  editCounts?: EditCounts | null;
  /** Where the workflow's share-edited history is: its History sheet, or its template card. */
  editHistoryHref?: string | null;
  baseUrl?: string;
}) {
  const usage = facts.usage;
  const dash = <span className="text-placeholder">—</span>;
  const edited = editCounts !== null && editCounts.share !== null;
  return (
    <section aria-label="Run figures">
      <StatStrip
        columns={
          (5 + (protectedAttempts > 0 ? 1 : 0) + (breakerTrips > 0 ? 1 : 0) + (edited ? 1 : 0)) as
            5 | 6 | 7 | 8
        }
      >
        <StatTile
          label="Active time"
          value={<Duration data-testid="run-duration" ms={facts.activeMs} />}
          secondary={
            facts.waitingMs > 0 || facts.waitingLive ? (
              <WaitingTime
                ms={facts.waitingMs}
                live={facts.waitingLive}
                className="text-status-waiting"
              />
            ) : undefined
          }
        />
        <StatTile
          label="Cost"
          value={
            usage ? (
              <Money data-testid="run-cost" usage={usage} />
            ) : noModelCalls ? (
              <Money data-testid="run-cost" usd={0} />
            ) : (
              dash
            )
          }
          secondary={
            budget !== null ? (
              <span data-testid="run-budget">
                of <Money usd={budget} /> budget
              </span>
            ) : noModelCalls ? (
              "No model calls"
            ) : (
              "No budget"
            )
          }
        />
        <StatTile
          label="Tokens"
          value={
            usage ? (
              <TokenCount value={usage.inputTokens + usage.outputTokens} usage={usage} />
            ) : noModelCalls ? (
              "None"
            ) : (
              dash
            )
          }
          secondary={
            usage ? (
              <>
                <TokenCount value={usage.inputTokens} label="in" focusable={false} /> ·{" "}
                <TokenCount value={usage.outputTokens} label="out" focusable={false} />
              </>
            ) : noModelCalls ? (
              "No agents ran"
            ) : undefined
          }
        />
        <StatTile
          label="Steps"
          value={
            progress ? (
              <span data-testid="run-steps">
                {progress.done} of {progress.total}
              </span>
            ) : (
              dash
            )
          }
          secondary={progress ? stepsLine(progress) : undefined}
        />
        {edited ? <EditedTile counts={editCounts} href={editHistoryHref} /> : null}
        {protectedAttempts > 0 ? (
          <StatTile
            label="Protected files"
            value={<span data-testid="run-protected">{protectedAttempts}</span>}
            secondary={protectedAttempts === 1 ? "change refused" : "changes refused"}
          />
        ) : null}
        {breakerTrips > 0 ? (
          <StatTile
            label="Breakers"
            value={<span data-testid="run-breakers">{breakerTrips}</span>}
            secondary={breakerTrips === 1 ? "pause" : "pauses"}
          />
        ) : null}
        <Output
          prUrl={facts.prUrl}
          createdRepo={createdRepo}
          runId={runId}
          written={written}
          baseUrl={baseUrl}
        />
      </StatStrip>
    </section>
  );
}

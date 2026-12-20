"use client";

import { PencilLineIcon } from "lucide-react";

import { Percent, StatStrip, StatTile } from "@/components/display";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";

import { formatWeek, runsLabel, type EditShare, type ShareBucket } from "./edit-share";

/** What a history view needs of `useEditShare`. */
export interface EditShareState {
  data: EditShare | undefined;
  error: string | null;
  retry: () => void;
}

function Share({ bucket }: { bucket: ShareBucket }) {
  return bucket.share === null ? (
    <span className="text-placeholder">—</span>
  ) : (
    <Percent value={bucket.share} />
  );
}

/** "Edited 12% · 5 runs" for a version with counted runs; nothing for one without. */
export function VersionShareLine({ bucket }: { bucket: ShareBucket | undefined }) {
  if (!bucket || bucket.runs === 0 || bucket.share === null) return null;
  return (
    <span className="text-meta text-foreground-secondary" data-testid="version-share">
      Edited <Percent value={bucket.share} /> · {runsLabel(bucket.runs)}
    </span>
  );
}

/** The share of the agent's lines people edited (14.3): last 30 days and all time as a stat
 * strip, then the last 12 weeks as a list. Weeks without runs show a placeholder. */
export function EditShareSection({ state }: { state: EditShareState }) {
  const { data, error, retry } = state;
  let body;
  if (error) body = <ErrorState message={error} onRetry={retry} />;
  else if (!data) body = <LoadingState rows={3} label="Loading the share edited…" />;
  else if (data.window.all_time.runs === 0) {
    body = <EmptyState icon={PencilLineIcon} message="No approved changes yet." />;
  } else {
    body = (
      <>
        <StatStrip columns={2}>
          <StatTile
            label="Last 30 days"
            value={<Share bucket={data.window.last_30_days} />}
            secondary={runsLabel(data.window.last_30_days.runs)}
          />
          <StatTile
            label="All time"
            value={<Share bucket={data.window.all_time} />}
            secondary={runsLabel(data.window.all_time.runs)}
          />
        </StatStrip>
        <ol aria-label="By week" data-testid="share-weeks" className="flex flex-col">
          {[...data.by_week].reverse().map((week) => (
            <li
              key={week.week_start}
              className="flex items-baseline justify-between gap-3 border-b border-divider py-1.5 text-body last:border-b-0"
            >
              <span className="text-foreground-secondary">
                Week of {formatWeek(week.week_start)}
              </span>
              <span className="flex items-baseline gap-2">
                {week.runs === 0 ? (
                  <span className="text-placeholder">—</span>
                ) : (
                  <>
                    <Share bucket={week} />
                    <span className="text-meta text-foreground-secondary">
                      {runsLabel(week.runs)}
                    </span>
                  </>
                )}
              </span>
            </li>
          ))}
        </ol>
      </>
    );
  }
  return (
    <section aria-labelledby="share-edited-heading" className="flex flex-col gap-3 p-3">
      <h3 id="share-edited-heading" className="text-caption font-medium text-muted-foreground">
        Share edited
      </h3>
      {body}
    </section>
  );
}

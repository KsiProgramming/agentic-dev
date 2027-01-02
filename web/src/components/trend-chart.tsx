import { cn } from "@/lib/utils";

export interface TrendPoint {
  /** The version or the date, under the chart. */
  label: string;
  /** Null: not measured, so a gap. */
  value: number | null;
  /** Whether the line from the point before may be drawn: the two versions are comparable. */
  joined: boolean;
  /** The value is a lower bound (a run had no price), and is read as "≥". */
  atLeast?: boolean;
}

/** The plot keeps this share of its width and height free at each side, so a dot is not cut. */
const PAD = 2;

function position(index: number, count: number): number {
  return count === 1 ? 50 : PAD + (index * (100 - 2 * PAD)) / (count - 1);
}

function height(value: number, max: number): number {
  return max === 0 ? 100 - PAD * 2 : 100 - PAD * 2 - (value / max) * (100 - PAD * 4);
}

function summary(title: string, points: TrendPoint[], format: (value: number) => string): string {
  const measured = points.filter((p): p is TrendPoint & { value: number } => p.value !== null);
  if (measured.length === 0) return `${title}: nothing measured in ${points.length} versions.`;
  const values = measured.map((p) => p.value);
  const latest = measured.at(-1)!;
  const read = (value: number, atLeast: boolean) => `${atLeast ? "≥ " : ""}${format(value)}`;
  // An extreme is only known from below when a lower bound could be it: any bound may be higher
  // than the highest, and one at the lowest value may be all there is to it.
  const lowest = Math.min(...values);
  const highest = Math.max(...values);
  const lowestOpen = measured.some((p) => p.atLeast && p.value === lowest);
  const highestOpen = measured.some((p) => p.atLeast);
  return `${title} over ${points.length} versions: latest ${read(latest.value, !!latest.atLeast)} (${latest.label}), lowest ${read(lowest, lowestOpen)}, highest ${read(highest, highestOpen)}.`;
}

/**
 * One figure over versions (design-language.md → Trend chart): a line with dots, broken where two
 * versions are not comparable or a value is missing. Values are read in the table beside it.
 * Positions are percentages, so it takes the width of its box without measuring it.
 */
export function TrendChart({
  title,
  points,
  format,
  max,
  className,
}: {
  title: string;
  points: TrendPoint[];
  format: (value: number) => string;
  /** The top of the scale; the highest value by default. The bottom is always 0. */
  max?: number;
  className?: string;
}) {
  const top = max ?? Math.max(0, ...points.map((p) => p.value ?? 0));
  const ticks = top === 0 ? [0] : [top, top / 2, 0];
  return (
    <figure className={cn("flex min-w-0 flex-col gap-2 rounded-lg border bg-card p-4", className)}>
      <figcaption className="text-caption font-medium text-muted-foreground">{title}</figcaption>
      <div className="flex min-w-0 gap-2">
        <div
          aria-hidden="true"
          className="relative h-32 w-14 shrink-0 text-caption text-muted-foreground tabular-nums"
        >
          {ticks.map((tick) => (
            <span
              key={tick}
              className="absolute right-0 -translate-y-1/2"
              style={{ top: `${height(tick, top)}%` }}
            >
              {format(tick)}
            </span>
          ))}
        </div>
        <svg
          role="img"
          aria-label={summary(title, points, format)}
          className="h-32 min-w-0 flex-1 overflow-visible"
        >
          {ticks.map((tick) => (
            <line
              key={tick}
              x1="0%"
              x2="100%"
              y1={`${height(tick, top)}%`}
              y2={`${height(tick, top)}%`}
              className="stroke-border"
              strokeWidth={1}
            />
          ))}
          {points.map((point, i) => {
            const before = points[i - 1];
            if (!point.joined || point.value === null || !before || before.value === null) {
              return null;
            }
            return (
              <line
                key={`line-${i}`}
                data-slot="trend-line"
                x1={`${position(i - 1, points.length)}%`}
                y1={`${height(before.value, top)}%`}
                x2={`${position(i, points.length)}%`}
                y2={`${height(point.value, top)}%`}
                className="stroke-foreground"
                strokeWidth={1.5}
              />
            );
          })}
          {points.map((point, i) =>
            point.value === null ? null : (
              <circle
                key={`dot-${i}`}
                data-slot="trend-dot"
                cx={`${position(i, points.length)}%`}
                cy={`${height(point.value, top)}%`}
                r={3}
                // Hollow: a lower bound, not the value.
                data-at-least={point.atLeast ? "" : undefined}
                className={point.atLeast ? "fill-card stroke-foreground" : "fill-foreground"}
                strokeWidth={point.atLeast ? 1.5 : 0}
              />
            ),
          )}
        </svg>
      </div>
      <div
        aria-hidden="true"
        className="flex justify-between gap-2 pl-16 text-caption text-muted-foreground tabular-nums"
      >
        <span className="truncate">{points[0]?.label}</span>
        {points.length > 1 ? <span className="truncate">{points.at(-1)?.label}</span> : null}
      </div>
    </figure>
  );
}

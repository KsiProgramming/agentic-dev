import type { ComponentProps } from "react";

import { numberFormat } from "@/lib/locale";
import { cn } from "@/lib/utils";
import { formatDuration } from "@/runs/summaries";

/** How long something took ("2m 05s"); "—" when it has not started. `precise` is in whole
 * milliseconds ("184 ms"), for a latency that would otherwise read "<1s". */
export function Duration({
  ms,
  precise = false,
  className,
  ...props
}: { ms: number | null; precise?: boolean } & Omit<ComponentProps<"span">, "children">) {
  return (
    <span className={cn("tabular-nums", className)} {...props}>
      {ms === null
        ? "—"
        : precise
          ? `${numberFormat({ maximumFractionDigits: 0 }).format(ms)} ms`
          : formatDuration(ms)}
    </span>
  );
}

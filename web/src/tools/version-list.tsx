"use client";

import { InfoIcon } from "lucide-react";

import { RelativeTime } from "@/components/display";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import type { ToolVersion } from "./api";

/** The versions of a tool, newest first. Each is a draft or published (neutral badges: colour
 * means status only, and a draft is not a run status); the MCP warnings sit under their version. */
export function VersionList({
  versions,
  selected,
  onSelect,
}: {
  versions: readonly ToolVersion[];
  selected: number;
  onSelect: (version: number) => void;
}) {
  const sorted = [...versions].sort((a, b) => b.version - a.version);
  return (
    <ul aria-label="Versions" className="flex flex-col gap-1">
      {sorted.map((v) => (
        <li key={v.version} className="flex flex-col gap-1">
          <button
            type="button"
            aria-current={v.version === selected ? "true" : undefined}
            onClick={() => onSelect(v.version)}
            className={cn(
              "flex w-full items-center justify-between gap-2 rounded-md border border-transparent px-3 py-2 text-left text-body outline-none hover:bg-surface-subtle focus-visible:ring-2 focus-visible:ring-ring/50",
              v.version === selected && "border-border bg-surface-subtle",
            )}
          >
            <span className="font-medium text-foreground">v{v.version}</span>
            <span className="flex min-w-0 items-center gap-2 text-meta text-foreground-secondary">
              {v.published && v.published_at ? (
                <RelativeTime iso={v.published_at} focusable={false} />
              ) : null}
              <Badge variant="outline" className="text-foreground">
                {v.published ? "Published" : "Draft"}
              </Badge>
            </span>
          </button>
          {(v.warnings ?? []).map((warning) => (
            <p
              key={warning}
              className="flex items-start gap-1.5 px-3 text-meta text-foreground-secondary"
            >
              <InfoIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
              <span>{warning}</span>
            </p>
          ))}
        </li>
      ))}
    </ul>
  );
}

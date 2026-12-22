"use client";

import { InfoIcon } from "lucide-react";

import { RelativeTime } from "@/components/display";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

/** What a version list needs of a version: `published_at` says whether it was published
 * (lesson 26: never the API's `published`, which means "a workflow may pin this"). */
export interface ListedVersion {
  version: number;
  published_at: string | null;
}

/** The versions of a tool or a skill, newest first. Each is a draft or published (neutral badges:
 * colour means status only, and a draft is not a run status); notes sit under their version. */
export function VersionList<V extends ListedVersion>({
  versions,
  selected,
  onSelect,
  notesOf,
}: {
  versions: readonly V[];
  selected: number;
  onSelect: (version: number) => void;
  notesOf?: (version: V) => string[];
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
              {v.published_at ? <RelativeTime iso={v.published_at} focusable={false} /> : null}
              <Badge variant="outline" className="text-foreground">
                {v.published_at !== null ? "Published" : "Draft"}
              </Badge>
            </span>
          </button>
          {(notesOf?.(v) ?? []).map((warning) => (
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

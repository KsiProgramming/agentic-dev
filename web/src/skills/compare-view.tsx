"use client";

import { GitCompareIcon } from "lucide-react";
import dynamic from "next/dynamic";
import { useId, useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { LG_UP, useMediaQuery } from "@/lib/use-media-query";
import { cn } from "@/lib/utils";

import { useSkillFiles, type FileRef, type SkillVersion } from "./api";
import { changesBetween, defaultAgainst, noChanges } from "./compare";

const DiffView = dynamic(() => import("@/runs/console/diff-view"), {
  ssr: false,
  loading: () => <LoadingState rows={6} label="Loading the diff…" />,
});

interface Part {
  key: string;
  label: string;
  /** For the diff's language. */
  path: string;
  change: "added" | "removed" | "changed";
  original: string | null;
  modified: string | null;
  /** The texts still to fetch. */
  fetch: { original?: FileRef; modified?: FileRef };
}

const CHANGE_LABEL = { added: "Added", removed: "Removed", changed: "Changed" } as const;

/** The selected version against another one (15.6): the description, needed tools, body and
 * each file that differs, one at a time in a read-only diff. */
export function CompareView({
  workspaceId,
  baseUrl,
  versions,
  selected,
  against,
  onAgainst,
}: {
  workspaceId: string;
  baseUrl?: string;
  versions: SkillVersion[];
  selected: number;
  /** Null: the default (the published version). */
  against: number | null;
  onAgainst: (version: number) => void;
}) {
  const sideBySide = useMediaQuery(LG_UP);
  const after = versions.find((v) => v.version === selected);
  const otherNumber = against ?? defaultAgainst(versions, selected);
  const before = versions.find((v) => v.version === otherNumber && v.version !== selected);
  if (!after || !before) {
    return (
      <EmptyState
        icon={GitCompareIcon}
        message="There is no other version to compare with."
        description="Edit or import a new version, then compare it here."
      />
    );
  }
  return (
    <div className="flex min-w-0 flex-col gap-4" data-testid="compare-view">
      <AgainstSelect
        versions={versions}
        selected={selected}
        value={before.version}
        onChange={onAgainst}
      />
      <Comparison
        key={`${before.version}-${after.version}`}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        before={before}
        after={after}
        sideBySide={sideBySide}
      />
    </div>
  );
}

function Comparison({
  workspaceId,
  baseUrl,
  before,
  after,
  sideBySide,
}: {
  workspaceId: string;
  baseUrl?: string;
  before: SkillVersion;
  after: SkillVersion;
  sideBySide: boolean;
}) {
  const changes = changesBetween(before, after);
  const [chosen, setChosen] = useState<string | null>(null);
  const parts: Part[] = [];
  if (changes.description) {
    parts.push({
      key: "description",
      label: "Description",
      path: "description.txt",
      change: "changed",
      original: before.description,
      modified: after.description,
      fetch: {},
    });
  }
  if (changes.body) {
    parts.push({
      key: "body",
      label: "Instructions",
      path: "SKILL.md",
      change: "changed",
      original: before.body,
      modified: after.body,
      fetch: {},
    });
  }
  for (const file of changes.files) {
    parts.push({
      key: `file:${file.path}`,
      label: file.path,
      path: file.path,
      change: file.change,
      original: file.change === "added" ? "" : null,
      modified: file.change === "removed" ? "" : null,
      fetch: {
        original:
          file.change === "added" ? undefined : { version: before.version, path: file.path },
        modified:
          file.change === "removed" ? undefined : { version: after.version, path: file.path },
      },
    });
  }
  const current = parts.find((p) => p.key === chosen) ?? parts[0];
  const refs = current ? [current.fetch.original, current.fetch.modified].filter((r) => !!r) : [];
  const texts = useSkillFiles(workspaceId, after.skill_id, refs, baseUrl);

  if (noChanges(changes)) {
    return <p className="text-meta text-foreground-secondary">No differences.</p>;
  }
  const textOf = (ref: FileRef | undefined, given: string | null) =>
    ref ? texts[refs.indexOf(ref)]?.data : (given ?? "");
  const failed = texts.find((t) => t.isError);

  return (
    <div className="flex min-w-0 flex-col gap-3">
      {changes.tools.added.length || changes.tools.removed.length ? (
        <section aria-label="Needed tools" className="flex flex-col gap-1">
          <h3 className="text-caption font-medium text-muted-foreground">Needed tools</h3>
          <ul className="flex flex-col gap-1 font-mono text-caption">
            {changes.tools.added.map((t) => (
              <li key={t} className="rounded-sm bg-diff-added-muted px-2 py-1">
                <span aria-hidden="true" className="text-diff-added">
                  +{" "}
                </span>
                <span className="sr-only">Added </span>
                {t}
              </li>
            ))}
            {changes.tools.removed.map((t) => (
              <li key={t} className="rounded-sm bg-diff-removed-muted px-2 py-1">
                <span aria-hidden="true" className="text-diff-removed">
                  −{" "}
                </span>
                <span className="sr-only">Removed </span>
                {t}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {parts.length > 0 ? (
        <ChangeList parts={parts} current={current?.key} onChoose={setChosen} />
      ) : null}
      {current ? (
        failed ? (
          <ErrorState
            message={failed.error.message}
            onRetry={() => texts.forEach((t) => void t.refetch())}
          />
        ) : texts.some((t) => t.isPending) ? (
          <LoadingState rows={6} label="Loading the file…" />
        ) : (
          <DiffBox
            key={`${current.key}-${sideBySide}`}
            testId="skill-diff"
            path={current.path}
            original={textOf(current.fetch.original, current.original) ?? ""}
            modified={textOf(current.fetch.modified, current.modified) ?? ""}
            sideBySide={sideBySide}
            labels={{
              original: `${current.label} in v${before.version}`,
              modified: `${current.label} in v${after.version}`,
            }}
          />
        )
      ) : null}
    </div>
  );
}

/** "Compare vN with": every other version, each said to be published or a draft. Shared with
 * the team prompts' comparison (15.9). */
export function AgainstSelect({
  versions,
  selected,
  value,
  onChange,
}: {
  versions: readonly { version: number; published_at: string | null }[];
  selected: number;
  value: number;
  onChange: (version: number) => void;
}) {
  const id = useId();
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Label htmlFor={id}>Compare v{selected} with</Label>
      <NativeSelect
        id={id}
        value={String(value)}
        onChange={(e) => onChange(Number(e.target.value))}
      >
        {versions
          .filter((v) => v.version !== selected)
          .map((v) => (
            <NativeSelectOption key={v.version} value={String(v.version)}>
              {`v${v.version} · ${v.published_at !== null ? "Published" : "Draft"}`}
            </NativeSelectOption>
          ))}
      </NativeSelect>
    </div>
  );
}

/** The parts that differ, one of them chosen. */
export function ChangeList({
  parts,
  current,
  onChoose,
}: {
  parts: readonly { key: string; label: string; change: keyof typeof CHANGE_LABEL }[];
  current: string | undefined;
  onChoose: (key: string) => void;
}) {
  return (
    <ul aria-label="Changes" className="flex flex-col gap-1">
      {parts.map((part) => (
        <li key={part.key}>
          <button
            type="button"
            aria-current={part.key === current ? "true" : undefined}
            onClick={() => onChoose(part.key)}
            className={cn(
              "flex w-full min-w-0 items-center justify-between gap-2 rounded-md border border-transparent px-3 py-1.5 text-left outline-none hover:bg-surface-subtle focus-visible:ring-2 focus-visible:ring-ring/50",
              part.key === current && "border-border bg-surface-subtle",
            )}
          >
            <span className="min-w-0 font-mono text-meta break-all">{part.label}</span>
            <Badge variant="outline" className="text-foreground">
              {CHANGE_LABEL[part.change]}
            </Badge>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** One part's two texts in the read-only diff view. */
export function DiffBox({
  testId,
  path,
  original,
  modified,
  sideBySide,
  labels,
}: {
  testId: string;
  path: string;
  original: string;
  modified: string;
  sideBySide: boolean;
  labels: { original: string; modified: string };
}) {
  return (
    <div className="h-96 min-w-0 overflow-hidden rounded-lg border" data-testid={testId}>
      <DiffView
        path={path}
        original={original}
        modified={modified}
        readOnly
        sideBySide={sideBySide}
        labels={labels}
      />
    </div>
  );
}

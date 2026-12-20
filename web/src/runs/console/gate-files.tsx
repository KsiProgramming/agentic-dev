"use client";

import { askHref } from "../questions/ask-href";
import {
  ArrowRightLeftIcon,
  FileDiffIcon,
  FileMinusIcon,
  FilePlusIcon,
  RotateCcwIcon,
  ShieldIcon,
  type LucideIcon,
} from "lucide-react";
import dynamic from "next/dynamic";
import { Component, useEffect, useId, useMemo, useState, type ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import type { Review, ReviewComment } from "../review";
import type { HunkWhy, WhyRef } from "../why";
import { ReviewComments } from "./review-comments";
import { zoneComments } from "./review-zone";
import { TurnPanel } from "./turn-panel";
import { WhyList } from "./why-list";
import type { Mark, ReviewFocus } from "./use-gate-decision";
import {
  fileKey,
  PROTECTED_RULE_LABEL,
  type FileChange,
  type FileChangeStatus,
  type NotEditableReason,
} from "../gates";

const DiffView = dynamic(() => import("./diff-view"), {
  ssr: false,
  loading: () => <DiffSkeleton />,
});

const STATUS: Record<FileChangeStatus, { icon: LucideIcon; label: string }> = {
  added: { icon: FilePlusIcon, label: "Added" },
  modified: { icon: FileDiffIcon, label: "Modified" },
  deleted: { icon: FileMinusIcon, label: "Deleted" },
  renamed: { icon: ArrowRightLeftIcon, label: "Renamed" },
};

/** Why a file has no diff to edit, for people. */
export const READ_ONLY_REASON: Record<NotEditableReason, string> = {
  binary: "Binary file: not shown.",
  too_large: "Too large to show (over 256 KB).",
  over_limit: "Past the review limit (50 files, 512 KB in all): not shown.",
  deleted: "Deleted: nothing to edit.",
  renamed: "Renamed: shown in the pull request, not here.",
};

/** One file of a gate as the files view shows it: its change, the two texts to compare and
 * whether the approver edited it. */
export interface GateFile {
  change: FileChange;
  original: string;
  modified: string;
  edited: boolean;
}

export function StatusLabel({ status }: { status: FileChangeStatus }) {
  const { icon: Icon, label } = STATUS[status];
  return (
    <span className="inline-flex items-center gap-1 text-caption text-muted-foreground">
      <Icon aria-hidden="true" className="size-3.5" />
      {label}
    </span>
  );
}

/** The neutral "Protected" mark of a file no writer may change (13.5), with where the
 * protection comes from. Never a status colour: it says what the file is, not how it went. */
export function ProtectedMark({ change }: { change: FileChange }) {
  if (!change.protected) return null;
  return (
    <Badge
      variant="outline"
      data-testid="protected-mark"
      title={PROTECTED_RULE_LABEL[change.protected]}
    >
      <ShieldIcon aria-hidden="true" data-icon="inline-start" />
      Protected · {PROTECTED_RULE_LABEL[change.protected]}
    </Badge>
  );
}

function DiffSkeleton() {
  return (
    <div className="flex h-full flex-col gap-2 p-4" data-testid="diff-loading">
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="h-4 w-2/3" />
      <Skeleton className="h-4 w-1/2" />
    </div>
  );
}

/** Shows the error state, with Retry, if the editor cannot be loaded. */
class DiffBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="p-4">
        <Alert variant="destructive">
          <AlertDescription className="flex flex-wrap items-center gap-2">
            The editor could not be loaded.
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => this.setState({ failed: false })}
            >
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      </div>
    );
  }
}

/**
 * A gate's changed files (tech-stack → Review sheet): a list (a picker below 1024 px) and the
 * selected file's diff. With `onEdit`, editable files take edits on their modified side, and
 * edited ones can be discarded.
 */
export function GateFilesView({
  files,
  wide,
  onEdit,
  onDiscard,
  review,
  focus,
  runId,
  onPanel,
}: {
  files: GateFile[];
  /** From 1024 px: the list beside a side-by-side diff; below, a picker above an inline one. */
  wide: boolean;
  onEdit?: (change: FileChange, text: string) => void;
  onDiscard?: (change: FileChange) => void;
  /** The independent review (13.6): its comments are listed above the files, and the diff shows
   * them under their lines. `onMark` (a waiting gate) adds the send back, leave or dismiss
   * choice to each (13.12). */
  review?: {
    review: Review;
    marks?: Readonly<Record<string, Mark>>;
    onMark?: (fingerprint: string, mark: Mark) => void;
  } | null;
  /** The comment the review's list chose before the files opened: its file and line. */
  focus?: ReviewFocus | null;
  /** The run the changes belong to: with it, a file's why (14.2) is shown beside its diff. */
  runId?: string;
  /** Given a function that closes the turn panel and says if it was open, or `null` while it is
   * not: the sheet calls it on `Esc`, so the panel closes before the sheet does. */
  onPanel?: (close: (() => boolean) | null) => void;
}) {
  const pickerId = useId();
  const [selectedKey, setSelectedKey] = useState(() => {
    const asked = focus ? files.find((f) => fileKey(f.change) === fileKey(focus)) : undefined;
    const first = asked ?? files.find((f) => f.change.editable) ?? files[0];
    return first ? fileKey(first.change) : null;
  });
  // The line to bring into view, for the file it belongs to.
  const [reveal, setReveal] = useState<{ key: string; line: number; nonce: number } | null>(() =>
    focus?.line ? { key: fileKey(focus), line: focus.line, nonce: focus.nonce } : null,
  );
  const selectComment = (comment: ReviewComment) => {
    if (!comment.nodeId) return;
    const key = fileKey({ nodeId: comment.nodeId, path: comment.path });
    if (!files.some((f) => fileKey(f.change) === key)) return;
    setSelectedKey(key);
    setReveal((r) =>
      comment.line ? { key, line: comment.line, nonce: (r?.nonce ?? 0) + 1 } : null,
    );
  };
  // Bumped when a file's edits are discarded, so its editor starts again from the original.
  const [resets, setResets] = useState<Record<string, number>>({});
  const selected = files.find((f) => fileKey(f.change) === selectedKey) ?? files[0];

  // Who wrote each hunk (14.2): the hunks the diff drew, and the turn being read, if any. They
  // belong to one file's text, so a file switch or an edit starts them again.
  const selectedWhy = selected?.change.why ?? null;
  // The attribution is of the text the run wrote: an edited file has no why until it is discarded.
  const whyOf = useMemo(
    () => (runId && selectedWhy && !selected?.edited ? { why: selectedWhy, runId } : null),
    [runId, selectedWhy, selected?.edited],
  );
  const selectedFileKey = selected ? fileKey(selected.change) : null;
  const scope = `${selectedFileKey}#${whyOf ? "why" : "none"}`;
  const [seen, setSeen] = useState<{
    scope: string;
    hunks: HunkWhy[] | null;
    turn: { hunk: HunkWhy; ref: WhyRef } | null;
    revealed: string | null;
  }>({ scope, hunks: null, turn: null, revealed: null });
  const here = seen.scope === scope ? seen : { scope, hunks: null, turn: null, revealed: null };
  const { hunks, turn, revealed } = here;
  const update = (change: Partial<typeof seen>) =>
    setSeen((prev) => ({ ...(prev.scope === scope ? prev : here), ...change }));
  const onHunks = (next: HunkWhy[]) =>
    setSeen((prev) => {
      const base = prev.scope === scope ? prev : here;
      return JSON.stringify(base.hunks) === JSON.stringify(next) ? base : { ...base, hunks: next };
    });
  useEffect(() => {
    onPanel?.(turn ? () => (update({ turn: null }), true) : null);
    return () => onPanel?.(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onPanel, turn]);
  const reveal_ = (hunk: HunkWhy) => {
    update({ revealed: hunk.id });
    if (selectedFileKey)
      setReveal((r) => ({
        key: selectedFileKey,
        line: Math.max(1, hunk.start),
        nonce: (r?.nonce ?? 0) + 1,
      }));
  };

  const comments = review?.review.comments;
  const change = selected?.change;
  const zones = useMemo(
    () => (comments && change ? zoneComments(comments, change) : []),
    [comments, change],
  );

  if (!selected) {
    return <p className="p-4 text-muted-foreground">No files changed.</p>;
  }
  const key = fileKey(selected.change);
  const editable = onEdit !== undefined && selected.change.editable;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {review && (review.review.comments.length > 0 || review.review.failedLenses.length > 0) ? (
        <div className="max-h-[35svh] shrink-0 overflow-y-auto border-b px-4 py-3">
          <ReviewComments
            review={review.review}
            marks={review.marks}
            onMark={review.onMark}
            onSelect={selectComment}
          />
        </div>
      ) : null}
      <div className={cn("flex min-h-0 flex-1", wide ? "flex-row" : "flex-col")}>
        {wide ? (
          <nav aria-label="Changed files" className="w-72 shrink-0 overflow-y-auto border-r">
            <ul className="flex flex-col py-1">
              {files.map((file) => {
                const current = fileKey(file.change) === key;
                return (
                  <li key={fileKey(file.change)}>
                    <button
                      type="button"
                      aria-current={current ? "true" : undefined}
                      onClick={() => setSelectedKey(fileKey(file.change))}
                      className={cn(
                        "flex w-full flex-col gap-0.5 px-3 py-2 text-left outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset",
                        current && "bg-muted",
                      )}
                    >
                      <span className="font-mono text-meta break-all">{file.change.path}</span>
                      <span className="flex flex-wrap items-center gap-2">
                        <StatusLabel status={file.change.status} />
                        {file.edited ? <Badge variant="secondary">Edited</Badge> : null}
                        <ProtectedMark change={file.change} />
                        {!file.change.editable ? (
                          <span className="text-caption text-muted-foreground">Read-only</span>
                        ) : null}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
        ) : (
          <div className="flex flex-col gap-1 border-b px-4 py-2">
            <label htmlFor={pickerId} className="text-caption text-muted-foreground">
              File {files.indexOf(selected) + 1} of {files.length}
            </label>
            <NativeSelect
              id={pickerId}
              className="w-full"
              value={key}
              onChange={(e) => setSelectedKey(e.target.value)}
            >
              {files.map((file) => (
                <NativeSelectOption key={fileKey(file.change)} value={fileKey(file.change)}>
                  {file.change.path}
                  {file.edited ? " (edited)" : ""}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
        )}

        <section aria-label={selected.change.path} className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="flex flex-wrap items-center gap-2 border-b px-4 py-2">
            <span className="min-w-0 font-mono text-meta break-all">
              {selected.change.oldPath ? `${selected.change.oldPath} → ` : ""}
              {selected.change.path}
            </span>
            <StatusLabel status={selected.change.status} />
            <ProtectedMark change={selected.change} />
            {selected.edited ? <Badge variant="secondary">Edited</Badge> : null}
            {selected.edited && onDiscard ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="ml-auto"
                onClick={() => {
                  onDiscard(selected.change);
                  setResets((r) => ({ ...r, [key]: (r[key] ?? 0) + 1 }));
                }}
              >
                <RotateCcwIcon aria-hidden="true" data-icon="inline-start" />
                Discard edits
              </Button>
            ) : null}
          </div>
          {selected.change.reason ? (
            <p className="p-4 text-muted-foreground" data-testid="read-only-reason">
              {READ_ONLY_REASON[selected.change.reason]}
            </p>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col">
              {runId && selectedWhy ? (
                selected.edited ? (
                  <p className="border-b px-4 py-1.5 text-meta text-foreground-secondary">
                    You edited this file, so who wrote each line is not shown until the edits are
                    discarded.
                  </p>
                ) : (
                  <WhyList
                    hunks={hunks}
                    runId={runId}
                    defaultOpen={wide}
                    selectedId={turn?.hunk.id ?? revealed}
                    onReveal={reveal_}
                    askHref={(hunk) => askHref(runId, selected.change.path, hunk)}
                    onOpen={(hunk) => {
                      reveal_(hunk);
                      update({ turn: { hunk, ref: hunk.last } });
                    }}
                  />
                )
              ) : null}
              <div className="flex min-h-0 flex-1 flex-row">
                <div
                  className={cn("min-h-56 min-w-0 flex-1", turn && (wide ? "" : "hidden"))}
                  data-testid="diff"
                >
                  <DiffBoundary>
                    <DiffView
                      key={`${key}#${resets[key] ?? 0}`}
                      path={`${selected.change.nodeId}/${selected.change.path}`}
                      original={selected.original}
                      modified={selected.modified}
                      readOnly={!editable}
                      sideBySide={wide}
                      comments={zones}
                      why={whyOf}
                      onHunks={onHunks}
                      reveal={reveal?.key === key ? reveal : null}
                      onChange={editable ? (text) => onEdit(selected.change, text) : undefined}
                      labels={{
                        original: `${selected.change.path}, before`,
                        modified: editable
                          ? `${selected.change.path}, after (editable)`
                          : `${selected.change.path}, after`,
                      }}
                    />
                  </DiffBoundary>
                </div>
                {turn && runId ? (
                  <div
                    className={cn(
                      "flex min-h-0 min-w-0",
                      wide ? "w-[min(480px,45%)] shrink-0 border-l" : "flex-1",
                    )}
                  >
                    <TurnPanel
                      runId={runId}
                      hunk={turn.hunk}
                      selected={turn.ref}
                      onSelect={(ref) => update({ turn: { hunk: turn.hunk, ref } })}
                      onBack={wide ? undefined : () => update({ turn: null })}
                      onClose={() => update({ turn: null })}
                      askHref={askHref(runId, selected.change.path, turn.hunk)}
                    />
                  </div>
                ) : null}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

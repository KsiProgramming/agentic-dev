"use client";

import { SparklesIcon } from "lucide-react";
import { useEffect, useState, type RefObject } from "react";

import { Duration, Money } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";

import {
  isLive,
  useDefinition,
  useDefinitionFile,
  type Definition,
  type DraftedTemplate,
} from "./api";
import { CancelDefinitionButton } from "./cancel-button";
import { DraftRequestForm } from "./request-form";
import { sectionName, sectionTitles } from "./sections";
import { badgeOfDefinition, outcomeText, usageOfDraft } from "./status";

/**
 * "Fill from a file" at the top of the publish sheet (15.5): the file, the draft's progress, and
 * its details put into the sheet's fields. `typed` says the person has changed a field, so the
 * fill asks before replacing it. `draftId` is the caller's, so closing the sheet keeps the draft.
 */
export function FillFromFile({
  workspaceId,
  baseUrl,
  workflowId,
  version,
  draftId,
  autoFill,
  handledRef,
  onDraftId,
  typed,
  onFill,
}: {
  workspaceId: string;
  baseUrl?: string;
  workflowId: string;
  version: number;
  draftId: string | null;
  /** Put a finished draft into the fields without being asked: only one asked for here. */
  autoFill: boolean;
  /** The draft already put into the fields (or asked about), so it happens once. */
  handledRef: RefObject<string | null>;
  onDraftId: (id: string | null) => void;
  typed: boolean;
  onFill: (template: DraftedTemplate, draftId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const query = useDefinition(workspaceId, draftId, baseUrl);
  const draft = draftId === null ? undefined : (query.data ?? undefined);
  const [asking, setAsking] = useState<Definition | null>(null);

  useEffect(() => {
    if (!autoFill || !draft?.template || draft.status !== "ready") return;
    if (handledRef.current === draft.id) return;
    // A template saved from this draft already is what the fields hold.
    if (draft.saved.template) return;
    handledRef.current = draft.id;
    if (typed) queueMicrotask(() => setAsking(draft));
    else onFill(draft.template, draft.id);
  }, [draft, typed, onFill, autoFill, handledRef]);
  const file = useDefinitionFile(workspaceId, draftId ?? "", !!draft?.template, baseUrl);

  const heading = (
    <h3 className="text-caption font-medium text-muted-foreground">Fill from a file</h3>
  );

  if (draftId === null) {
    return (
      <section aria-label="Fill from a file" className="flex flex-col gap-3">
        {open ? (
          <>
            {heading}
            <p className="text-meta text-foreground-secondary">
              An agent reads the file and drafts the name, description, icon and parameters. You
              check them before publishing.
            </p>
            <DraftRequestForm
              workspaceId={workspaceId}
              baseUrl={baseUrl}
              kind="template"
              workflow={{ id: workflowId, version }}
              onStarted={(next) => onDraftId(next.id)}
              onCancel={() => setOpen(false)}
            />
          </>
        ) : (
          <div>
            <Button type="button" variant="outline" onClick={() => setOpen(true)}>
              <SparklesIcon aria-hidden="true" data-icon="inline-start" />
              Fill from a file
            </Button>
          </div>
        )}
      </section>
    );
  }

  const another = (
    <Button type="button" variant="ghost" size="sm" onClick={() => onDraftId(null)}>
      Use another file
    </Button>
  );
  const badge = draft ? badgeOfDefinition(draft.status, draft.failure) : null;
  const outcome = draft ? outcomeText(draft) : null;
  return (
    <section
      aria-label="Fill from a file"
      className="flex flex-col gap-3 rounded-lg border p-3"
      data-testid="fill-from-file"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        {heading}
        {badge ? <StatusBadge status={badge.status} label={badge.label} /> : null}
      </div>
      {query.isError ? (
        <ErrorState message={query.error.message} onRetry={() => void query.refetch()} />
      ) : query.isPending ? (
        <LoadingState rows={2} label="Loading the draft…" />
      ) : !draft ? (
        <>
          <p className="text-meta text-foreground-secondary">There is no such draft.</p>
          <div>{another}</div>
        </>
      ) : (
        <>
          <p className="font-mono text-meta break-all">{draft.file.name}</p>
          {isLive(draft.status) ? (
            <>
              <p role="status" className="text-meta text-foreground-secondary">
                {draft.status === "queued"
                  ? "Waiting for a worker to pick the draft up…"
                  : "The agent is reading the file…"}
              </p>
              <div>
                <CancelDefinitionButton workspaceId={workspaceId} draft={draft} baseUrl={baseUrl} />
              </div>
            </>
          ) : null}
          {draft.usage ? (
            <p className="flex flex-wrap items-center gap-x-3 text-meta text-foreground-secondary">
              <Money usage={usageOfDraft(draft.usage)} />
              <Duration ms={draft.usage.seconds * 1000} />
            </p>
          ) : null}
          {draft.template?.sections?.length ? (
            <p className="text-meta break-words text-foreground-secondary">
              Drafted from{" "}
              {draft.template.sections
                .map((id) =>
                  sectionName(id, file.data ? sectionTitles(file.data.text, file.data.name) : {}),
                )
                .join(", ")}
            </p>
          ) : null}
          {draft.file.redactions > 0 ? (
            <p className="text-meta text-foreground-secondary">
              {draft.file.redactions === 1
                ? "1 token-shaped value was"
                : `${draft.file.redactions} token-shaped values were`}{" "}
              replaced before the file was stored or sent to a model.
            </p>
          ) : null}
          {outcome ? (
            <Alert variant="destructive">
              <AlertDescription>{outcome}</AlertDescription>
            </Alert>
          ) : null}
          {!isLive(draft.status) ? (
            <div className="flex flex-wrap gap-2">
              {draft.template ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => (typed ? setAsking(draft) : onFill(draft.template!, draft.id))}
                >
                  {autoFill ? "Fill the fields again" : "Fill the fields"}
                </Button>
              ) : null}
              {another}
            </div>
          ) : null}
        </>
      )}
      <AlertDialog open={asking !== null} onOpenChange={(next) => (next ? null : setAsking(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Replace what is in the fields?</AlertDialogTitle>
            <AlertDialogDescription>
              The draft from the file replaces the name, description, icon and parameters you
              changed.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep mine</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (asking?.template) onFill(asking.template, asking.id);
              }}
            >
              Replace
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ThumbsDownIcon, ThumbsUpIcon } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";

import { createApiClient } from "@/api/client";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";

import { runDetailKey } from "../use-run-detail";

type Rating = components["schemas"]["RunRatingOut"];
type Value = Rating["value"];

/** The longest note the API takes (`RunRatingIn.note`). */
export const NOTE_MAX = 500;

const WORDS: Record<Value, string> = { up: "useful", down: "not useful" };

function failure(status: number): string {
  if (status === 409) return "The run has not ended, so it cannot be rated yet.";
  if (status === 404) return "The run was not found.";
  if (status === 422) return `The note is too long (at most ${NOTE_MAX} characters).`;
  return `The rating could not be saved (HTTP ${status}).`;
}

/**
 * "Was this run useful?" on an ended run (9.9): a thumbs up and a thumbs down, and the rating as
 * given. A button opens a dialog for an optional note, which the person's rating is saved with; a
 * rated run's dialog can also remove the rating. A rating is the workspace's judgement of the run;
 * it can promote the run's workflow version to a template, or take it out of them. The note is the
 * person's text and is shown as text only.
 */
export function RunRating({
  runId,
  workspaceId,
  rating,
  baseUrl,
}: {
  runId: string;
  workspaceId: string;
  rating: Rating | null | undefined;
  baseUrl?: string;
}) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState<Value>("up");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const noteId = useId();

  const refresh = () => queryClient.invalidateQueries({ queryKey: runDetailKey(runId) });
  const save = useMutation({
    mutationFn: async () => {
      const { response } = await createApiClient(baseUrl).PUT("/runs/{run_id}/rating", {
        params: { path: { run_id: runId }, query: { workspace_id: workspaceId } },
        body: { value, note: note.trim() === "" ? null : note.trim() },
      });
      if (!response.ok) throw new Error(failure(response.status));
    },
    onSuccess: async () => {
      await refresh();
      setOpen(false);
      toast.success(`Thanks, you rated the run ${WORDS[value]}`);
    },
    onError: (err) => setError(err instanceof TypeError ? "Could not reach the API." : err.message),
  });
  const clear = useMutation({
    mutationFn: async () => {
      const { response } = await createApiClient(baseUrl).DELETE("/runs/{run_id}/rating", {
        params: { path: { run_id: runId }, query: { workspace_id: workspaceId } },
      });
      if (!response.ok) throw new Error(failure(response.status));
    },
    onSuccess: async () => {
      await refresh();
      setOpen(false);
      toast.success("Rating removed");
    },
    onError: (err) => setError(err instanceof TypeError ? "Could not reach the API." : err.message),
  });
  const busy = save.isPending || clear.isPending;

  function choose(next: Value) {
    setValue(next);
    // Choosing the value it already has edits its note; the other one starts without it.
    setNote(rating?.value === next ? (rating.note ?? "") : "");
    setError(null);
    setOpen(true);
  }

  return (
    <>
      <div
        role="group"
        aria-label="Was this run useful?"
        data-testid="run-rating"
        className="flex items-center gap-1.5"
      >
        {rating ? (
          <span data-testid="run-rating-given" className="text-meta text-foreground-secondary">
            Rated {WORDS[rating.value]}
          </span>
        ) : (
          <span className="hidden text-meta text-foreground-secondary md:inline" aria-hidden="true">
            Was this run useful?
          </span>
        )}
        {(["up", "down"] as const).map((v) => (
          <Button
            key={v}
            type="button"
            variant="outline"
            size="icon-sm"
            aria-pressed={rating?.value === v}
            aria-label={v === "up" ? "Rate this run useful" : "Rate this run not useful"}
            onClick={() => choose(v)}
          >
            {v === "up" ? (
              <ThumbsUpIcon aria-hidden="true" />
            ) : (
              <ThumbsDownIcon aria-hidden="true" />
            )}
          </Button>
        ))}
      </div>
      <Dialog open={open} onOpenChange={(next) => (busy ? undefined : setOpen(next))}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rate this run {WORDS[value]}</DialogTitle>
            <DialogDescription>
              Ratings, with how the runs of a workflow version ended, decide whether it is offered
              as a template to your workspace and to the Architect.
            </DialogDescription>
          </DialogHeader>
          <form
            id={`${noteId}-form`}
            onSubmit={(e) => {
              e.preventDefault();
              setError(null);
              save.mutate();
            }}
          >
            <Field>
              <FieldLabel htmlFor={noteId}>Note (optional)</FieldLabel>
              <Textarea
                id={noteId}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={NOTE_MAX}
                rows={3}
                aria-describedby={`${noteId}-help`}
              />
              <FieldDescription id={`${noteId}-help`}>
                Plain text, {note.length} of {NOTE_MAX} characters. It is kept with the rating and
                is not written to the audit log.
              </FieldDescription>
            </Field>
          </form>
          {error ? (
            <p role="alert" className="text-meta text-status-failed">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            {rating ? (
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => {
                  setError(null);
                  clear.mutate();
                }}
              >
                {clear.isPending ? "Removing…" : "Remove rating"}
              </Button>
            ) : null}
            <Button type="button" variant="outline" disabled={busy} onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" form={`${noteId}-form`} disabled={busy}>
              {save.isPending ? "Saving…" : "Save rating"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

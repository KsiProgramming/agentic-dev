"use client";

import { SendIcon, XIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { useGithubUser } from "@/api/queries";
import { TruncatedPath } from "@/components/display";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import { ProviderChoice, copilotOptions, type RunProvider } from "@/runs/new-run/provider-choice";
import { useDefaultProvider } from "@/runs/new-run/use-default-provider";
import { cn } from "@/lib/utils";

import type { QuestionAnchor, QuestionCreate } from "./api";

export const MAX_QUESTION_CHARS = 2000;

/**
 * The box a question is typed in. Enter sends, Shift+Enter starts a new line. The first question
 * of a run's conversation picks the provider; later ones keep it, so the choice is not offered
 * again. The anchor (lines of a file the question is about) is a chip that can be removed.
 */
export function QuestionComposer({
  workspaceId,
  first,
  anchor,
  onClearAnchor,
  initialText = "",
  busy,
  error,
  onSend,
  baseUrl,
}: {
  workspaceId: string;
  /** No question was asked of this run yet: offer the provider. */
  first: boolean;
  anchor: QuestionAnchor | null;
  onClearAnchor: () => void;
  initialText?: string;
  /** A question is being sent or is live: one at a time per run. */
  busy: boolean;
  error: string | null;
  onSend: (body: QuestionCreate) => Promise<boolean>;
  baseUrl?: string;
}) {
  const ids = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const [text, setText] = useState(initialText);
  const githubUser = useGithubUser({ workspaceId, baseUrl });
  const defaultProvider = useDefaultProvider({ workspaceId, baseUrl });
  const [pick, setPick] = useState<{ provider: RunProvider; connectionId: string } | null>(null);
  const accounts = copilotOptions(githubUser.data, githubUser.isError).usable;
  const provider: RunProvider =
    pick?.provider ??
    (defaultProvider.provider === "copilot" && accounts[0] ? "copilot" : "claude");
  const connectionId = pick?.connectionId ?? accounts[0]?.id ?? "";
  useEffect(() => {
    field.current?.focus();
  }, []);

  const trimmed = text.trim();
  const over = text.length > MAX_QUESTION_CHARS;

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (busy || !trimmed || over) return;
    const sent = await onSend({
      question: trimmed,
      anchor,
      ...(first
        ? {
            provider,
            copilot_connection_id: provider === "copilot" ? connectionId || undefined : undefined,
          }
        : {}),
    });
    if (sent) setText("");
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3 border-t px-4 py-3">
      {first ? (
        <ProviderChoice
          provider={provider}
          connectionId={connectionId}
          onChange={(next, id) => setPick({ provider: next, connectionId: id })}
          accounts={githubUser.data}
          failed={githubUser.isError}
          disabled={busy}
        />
      ) : null}
      {anchor ? (
        <div className="flex items-center gap-2 self-start rounded-md border px-2 py-1 text-caption">
          <TruncatedPath path={anchor.path} />
          <span className="text-foreground-secondary tabular-nums">
            lines {anchor.start_line}–{anchor.end_line}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            aria-label="Remove the lines this question is about"
            onClick={onClearAnchor}
          >
            <XIcon aria-hidden="true" />
          </Button>
        </div>
      ) : null}
      <Field data-invalid={over || error ? true : undefined}>
        <FieldLabel htmlFor={`${ids}-q`} className="sr-only">
          Your question about this run
        </FieldLabel>
        <Textarea
          id={`${ids}-q`}
          ref={field}
          rows={3}
          value={text}
          disabled={busy}
          placeholder="Why did the reviewer ask for changes?"
          aria-invalid={over || error ? true : undefined}
          aria-describedby={`${ids}-help`}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <div className="flex items-start justify-between gap-3">
          <FieldDescription
            id={`${ids}-help`}
            className={cn((over || error) && "text-status-failed")}
          >
            {error ??
              (over
                ? `Too long: at most ${MAX_QUESTION_CHARS} characters.`
                : "Answered from the run's record, read-only. Enter sends, Shift+Enter adds a line.")}
          </FieldDescription>
          <span
            className={cn(
              "text-caption text-muted-foreground tabular-nums",
              over && "text-status-failed",
            )}
          >
            {text.length}/{MAX_QUESTION_CHARS}
          </span>
        </div>
      </Field>
      <Button type="submit" className="self-end" disabled={busy || !trimmed || over}>
        <SendIcon aria-hidden="true" data-icon="inline-start" />
        Ask
      </Button>
    </form>
  );
}

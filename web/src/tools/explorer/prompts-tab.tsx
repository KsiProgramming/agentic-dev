"use client";

import { useMutation } from "@tanstack/react-query";
import { LoaderCircleIcon, MessageSquareIcon, PlayIcon, SendIcon } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { failure } from "@/api/errors";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InlineMarkup, previewOf, UntrustedMarkdown } from "@/components/markdown";
import { ENGLISH_NOTE, promptDefault } from "@/forms/schema-form/schema";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { numberFormat } from "@/lib/locale";
import { CaptureSheet } from "@/prompts/capture-sheet";

import {
  getPrompt,
  listPrompts,
  type ExplorerPrompt,
  type PromptMessage,
  type SessionRef,
} from "./api";
import { Ended, ListStates, MarkdownBox, MasterDetail, Panel, Row, Rows, useList } from "./parts";
import type { ExplorerSession } from "./use-explorer-session";

/** The server's prompts, and rendering one with its arguments. */
export function PromptsTab({ session, active }: { session: ExplorerSession; active: boolean }) {
  const list = useList(session, "prompts", "prompts", listPrompts, active);
  const [name, setName] = useState<string | null>(null);
  if (session.state.phase !== "open" && !list.data) {
    return <Ended onReconnect={session.reconnect} />;
  }
  return (
    <ListStates list={list} what="prompts" icon={MessageSquareIcon}>
      {(items) => {
        const chosen = items.find((p) => p.name === name) ?? items[0]!;
        return (
          <MasterDetail
            chosen={name}
            list={
              <Rows label="Prompts">
                {items.map((prompt) => (
                  <Row
                    key={prompt.name}
                    chosen={prompt.name === chosen.name}
                    onChoose={() => setName(prompt.name)}
                  >
                    <span className="truncate font-mono font-medium text-foreground">
                      {prompt.name}
                    </span>
                    {prompt.description ? (
                      <span className="line-clamp-2 text-caption text-foreground-secondary">
                        <InlineMarkup text={previewOf(prompt.description)} />
                      </span>
                    ) : null}
                  </Row>
                ))}
              </Rows>
            }
            detail={<Detail key={chosen.name} prompt={chosen} session={session} />}
          />
        );
      }}
    </ListStates>
  );
}

function Detail({ prompt, session }: { prompt: ExplorerPrompt; session: ExplorerSession }) {
  const state = session.state;
  const seen = state.phase === "open" || state.phase === "ended" ? state.ref : null;
  const ended = state.phase !== "open";
  const [capturing, setCapturing] = useState(false);
  return (
    <Panel
      title={<span className="font-mono">{prompt.name}</span>}
      actions={
        seen ? (
          <Button type="button" variant="outline" onClick={() => setCapturing(true)}>
            <SendIcon aria-hidden="true" data-icon="inline-start" />
            Publish as team prompt
          </Button>
        ) : null
      }
    >
      {prompt.description ? <UntrustedMarkdown text={prompt.description} htmlAsText /> : null}
      {ended ? <Ended onReconnect={session.reconnect} /> : null}
      {seen ? <Render prompt={prompt} session={session} sessionRef={seen} ended={ended} /> : null}
      {seen ? (
        <CaptureSheet
          open={capturing}
          onOpenChange={setCapturing}
          workspaceId={seen.workspaceId}
          baseUrl={seen.baseUrl}
          connectionId={seen.connectionId}
          promptName={prompt.name}
        />
      ) : null}
    </Panel>
  );
}

function Render({
  prompt,
  session,
  sessionRef,
  ended,
}: {
  prompt: ExplorerPrompt;
  session: ExplorerSession;
  sessionRef: SessionRef;
  ended: boolean;
}) {
  const uid = useId();
  const args = prompt.arguments ?? [];
  // The console's English for an argument that chooses the language of the answer.
  const english = (arg: (typeof args)[number]) => promptDefault(arg.name, arg.description ?? "");
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      args.flatMap((arg) => {
        const value = english(arg);
        return value === undefined ? [] : [[arg.name, value]];
      }),
    ),
  );
  const [attempted, setAttempted] = useState(false);
  const render = useMutation({
    mutationFn: (args: Record<string, string>) => getPrompt(sessionRef, prompt.name, args),
    onError: session.failed,
  });
  // A server may name an argument `constructor`: only what was typed counts.
  const typed = (name: string) => (Object.hasOwn(values, name) ? values[name]! : "");
  const missing = (name: string) => typed(name) === "";

  function submit(event: FormEvent) {
    event.preventDefault();
    if (args.some((a) => a.required && missing(a.name))) {
      setAttempted(true);
      return;
    }
    // An optional argument left empty is not sent.
    render.mutate(
      Object.fromEntries(args.filter((a) => !missing(a.name)).map((a) => [a.name, typed(a.name)])),
    );
  }

  return (
    <>
      <form onSubmit={submit} noValidate className="flex flex-col gap-3">
        {args.map((arg) => {
          const id = `${uid}-${arg.name}`;
          const invalid = attempted && arg.required && missing(arg.name);
          const note = english(arg) === undefined ? undefined : ENGLISH_NOTE;
          const help = [arg.description, note].filter(Boolean).join(" ");
          return (
            <Field key={arg.name} data-invalid={invalid || undefined}>
              <FieldLabel htmlFor={id}>
                {arg.required ? arg.name : `${arg.name} (optional)`}
              </FieldLabel>
              <Input
                id={id}
                autoComplete="off"
                value={typed(arg.name)}
                aria-invalid={invalid || undefined}
                aria-describedby={
                  [help ? `${id}-help` : "", invalid ? `${id}-error` : ""].join(" ").trim() ||
                  undefined
                }
                onChange={(e) => setValues((v) => ({ ...v, [arg.name]: e.target.value }))}
              />
              {help ? (
                <FieldDescription id={`${id}-help`}>
                  <InlineMarkup text={help} />
                </FieldDescription>
              ) : null}
              {invalid ? (
                <FieldMessage id={`${id}-error`}>{arg.name} is required.</FieldMessage>
              ) : null}
            </Field>
          );
        })}
        <div>
          <Button type="submit" disabled={render.isPending || ended}>
            {render.isPending ? (
              <LoaderCircleIcon
                aria-hidden="true"
                data-icon="inline-start"
                className="animate-spin"
              />
            ) : (
              <PlayIcon aria-hidden="true" data-icon="inline-start" />
            )}
            {render.isPending ? "Rendering…" : "Render"}
          </Button>
        </div>
      </form>
      {render.isError ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{failure(render.error)}</AlertDescription>
        </Alert>
      ) : null}
      {render.data ? (
        <section aria-label="Rendered messages" className="flex flex-col gap-3">
          {render.data.messages.length === 0 ? (
            <p className="text-meta text-foreground-secondary">The server sent no messages.</p>
          ) : (
            render.data.messages.map((message, i) => <Message key={i} message={message} />)
          )}
        </section>
      ) : null}
    </>
  );
}

function Message({ message }: { message: PromptMessage }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div>
        <Badge variant="outline">{message.role === "user" ? "User" : "Assistant"}</Badge>
      </div>
      {message.text != null ? (
        <MarkdownBox text={message.text} />
      ) : (
        <p className="text-meta break-all text-foreground-secondary">
          {message.type}
          {message.uri ? ` ${message.uri}` : null}
          {message.mime_type ? ` (${message.mime_type})` : null}
          {message.size != null ? `, ${numberFormat().format(message.size)} bytes` : null}. It is
          not shown.
        </p>
      )}
    </div>
  );
}

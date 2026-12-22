"use client";

import { useMutation } from "@tanstack/react-query";
import { BookOpenIcon, FileTextIcon, LoaderCircleIcon } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { failure } from "@/api/errors";
import { JsonView, parseJson } from "@/components/json-view";
import { UntrustedMarkdown } from "@/components/markdown";
import { ErrorState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { numberFormat } from "@/lib/locale";

import {
  listResources,
  listTemplates,
  readResource,
  type ExplorerResource,
  type ExplorerTemplate,
  type ResourceContent,
  type SessionRef,
} from "./api";
import {
  Ended,
  Label,
  ListStates,
  MasterDetail,
  Panel,
  PlainText,
  Row,
  Rows,
  useList,
} from "./parts";
import type { ExplorerSession } from "./use-explorer-session";

type Entry =
  | { key: string; kind: "resource"; resource: ExplorerResource }
  | { key: string; kind: "template"; template: ExplorerTemplate };

const entriesOf = (resources: ExplorerResource[], templates: ExplorerTemplate[]): Entry[] => [
  ...resources.map((r) => ({ key: `r:${r.uri}`, kind: "resource" as const, resource: r })),
  ...templates.map((t) => ({ key: `t:${t.uri_template}`, kind: "template" as const, template: t })),
];

const nameOf = (entry: Entry) =>
  entry.kind === "resource"
    ? (entry.resource.title ?? entry.resource.name)
    : (entry.template.title ?? entry.template.name);

const uriOf = (entry: Entry) =>
  entry.kind === "resource" ? entry.resource.uri : entry.template.uri_template;

/** The server's resources and resource templates as one list, and reading one. */
export function ResourcesTab({ session, active }: { session: ExplorerSession; active: boolean }) {
  const resources = useList(session, "resources", "resources", listResources, active);
  const templates = useList(session, "templates", "resources", listTemplates, active);
  const [chosen, setChosen] = useState<string | null>(null);
  if (session.state.phase !== "open" && !resources.data) {
    return <Ended onReconnect={session.reconnect} />;
  }
  // A server may offer only templates, so "empty" is said of both together.
  const both = {
    isError: resources.isError,
    error: resources.error,
    stale: resources.stale || templates.stale,
    isFetching: resources.isFetching || templates.isFetching,
    refetch: () => Promise.all([resources.refetch(), templates.refetch()]),
    data:
      resources.data && !templates.isPending
        ? { items: entriesOf(resources.data.items, templates.data?.items ?? []) }
        : undefined,
  };
  return (
    <div className="flex flex-col gap-3">
      {templates.isError ? (
        <ErrorState message={templates.error.message} onRetry={() => void templates.refetch()} />
      ) : null}
      <ListStates list={both} what="resources" icon={BookOpenIcon}>
        {(entries) => {
          const entry = entries.find((e) => e.key === chosen) ?? entries[0]!;
          return (
            <MasterDetail
              chosen={chosen}
              list={
                <Rows label="Resources">
                  {entries.map((e) => (
                    <Row key={e.key} chosen={e.key === entry.key} onChoose={() => setChosen(e.key)}>
                      <span className="truncate font-medium text-foreground">{nameOf(e)}</span>
                      <span className="truncate font-mono text-caption text-foreground-secondary">
                        {uriOf(e)}
                      </span>
                      {e.kind === "template" ? (
                        <span className="text-caption text-muted-foreground">Template</span>
                      ) : null}
                    </Row>
                  ))}
                </Rows>
              }
              detail={<Detail key={entry.key} entry={entry} session={session} />}
            />
          );
        }}
      </ListStates>
    </div>
  );
}

function Detail({ entry, session }: { entry: Entry; session: ExplorerSession }) {
  const state = session.state;
  const seen = state.phase === "open" || state.phase === "ended" ? state.ref : null;
  const ended = state.phase !== "open";
  const described = entry.kind === "resource" ? entry.resource : entry.template;
  return (
    <>
      <Panel title={nameOf(entry)}>
        <p className="font-mono text-meta break-all text-foreground">{uriOf(entry)}</p>
        {described.description ? (
          <UntrustedMarkdown text={described.description} htmlAsText />
        ) : null}
        {described.mime_type ? (
          <p className="text-meta text-foreground-secondary">
            Type <span className="font-mono">{described.mime_type}</span>
          </p>
        ) : null}
        {ended ? <Ended onReconnect={session.reconnect} /> : null}
        {seen ? <Read entry={entry} session={session} sessionRef={seen} ended={ended} /> : null}
      </Panel>
    </>
  );
}

function Read({
  entry,
  session,
  sessionRef,
  ended,
}: {
  entry: Entry;
  session: ExplorerSession;
  sessionRef: SessionRef;
  ended: boolean;
}) {
  const uid = useId();
  const [values, setValues] = useState<Record<string, string>>({});
  const read = useMutation({
    mutationFn: () =>
      readResource(
        sessionRef,
        entry.kind === "resource"
          ? { uri: entry.resource.uri }
          : { uri_template: entry.template.uri_template, values },
      ),
    onError: session.failed,
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    read.mutate();
  }

  return (
    <>
      <form onSubmit={submit} noValidate className="flex flex-col gap-3">
        {entry.kind === "template"
          ? entry.template.variables.map((variable) => (
              <Field key={variable}>
                <FieldLabel htmlFor={`${uid}-${variable}`}>{variable}</FieldLabel>
                <Input
                  id={`${uid}-${variable}`}
                  autoComplete="off"
                  value={values[variable] ?? ""}
                  onChange={(e) => setValues((v) => ({ ...v, [variable]: e.target.value }))}
                />
              </Field>
            ))
          : null}
        <div>
          <Button type="submit" disabled={read.isPending || ended}>
            {read.isPending ? (
              <LoaderCircleIcon
                aria-hidden="true"
                data-icon="inline-start"
                className="animate-spin"
              />
            ) : (
              <FileTextIcon aria-hidden="true" data-icon="inline-start" />
            )}
            {read.isPending ? "Reading…" : "Read"}
          </Button>
        </div>
      </form>
      {read.isError ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{failure(read.error)}</AlertDescription>
        </Alert>
      ) : null}
      {read.data ? (
        <section aria-label="Resource content" className="flex flex-col gap-4">
          {read.data.contents.length === 0 ? (
            <p className="text-meta text-foreground-secondary">The server sent no content.</p>
          ) : (
            read.data.contents.map((content, i) => <Content key={i} content={content} />)
          )}
        </section>
      ) : null}
    </>
  );
}

/** The `---` block a Markdown file (a skill) may start with: YAML, not Markdown. */
const FRONT_MATTER = /^---\r?\n([\s\S]*?)\r?\n---[ \t]*(\r?\n|$)/;

function MarkdownResource({ text }: { text: string }) {
  const front = FRONT_MATTER.exec(text);
  return (
    <>
      {front ? <PlainText mono text={front[1]!} /> : null}
      <UntrustedMarkdown text={front ? text.slice(front[0].length) : text} htmlAsText document />
    </>
  );
}

/** One part of a read resource. Markdown is sanitised, JSON is shown as a tree, anything else
 * (HTML included) as text; a binary part is named, never shown. */
export function Content({ content }: { content: ResourceContent }) {
  const type = content.mime_type?.split(";")[0]?.trim().toLowerCase() ?? "";
  const json =
    content.text != null && (type === "application/json" || type.endsWith("+json"))
      ? parseJson(content.text)
      : undefined;
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Label>
        <span className="font-mono break-all">{content.uri}</span>
        {type ? ` · ${type}` : null}
      </Label>
      {content.binary || content.text == null ? (
        <p className="text-meta text-foreground-secondary">
          Binary content of {numberFormat().format(content.size)} bytes. It is not shown.
        </p>
      ) : json !== undefined ? (
        <JsonView value={json} openDepth={2} />
      ) : type === "text/markdown" ? (
        <MarkdownResource text={content.text} />
      ) : (
        <PlainText mono text={content.text} />
      )}
    </div>
  );
}

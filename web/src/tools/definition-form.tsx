"use client";

import { InfoIcon, LoaderCircleIcon, RotateCwIcon } from "lucide-react";
import { useId, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { toast } from "sonner";

import { JsonView } from "@/components/json-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";
import { cn } from "@/lib/utils";

import {
  useAddToolVersion,
  useCreateTool,
  useRemoteTools,
  useToolConnections,
  type ToolDefinition,
  type ToolVersion,
} from "./api";
import { listingProblem, refusalOf, type FormField, type Refusal } from "./definition-errors";
import { LEGS, type LegKey } from "./legs";
import { editorFor, SchemaEditor, schemaOf, type EditorState } from "./schema-editor";

/** Mirrors `TOOL_ID_PATTERN` in `agentic_runtime.custom_tools`. */
export const TOOL_ID_PATTERN = /^[a-z][a-z0-9_]{0,47}$/;
export const TIMEOUT_DEFAULT_S = 10;
export const TIMEOUT_MAX_S = 60;

/** A tool id suggested from a server tool's name: lower case, `_` for anything else, starting
 * with a letter; empty when the name has no letter. */
export function suggestToolId(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^[^a-z]+/, "")
    .slice(0, 48)
    .replace(/_+$/, "");
}

/** What a new tool starts with when it is made from the explorer (15.8). The three legs are not
 * here: they are always asked. */
export interface ToolPrefill {
  id: string;
  connectionId: string;
  remoteTool: string;
  description: string;
}

export type DefinitionMode =
  | { kind: "new"; prefill?: ToolPrefill }
  /** A new version of a tool, prefilled from `from`; it keeps the tool's connection. */
  | { kind: "version"; toolId: string; from?: ToolVersion };

type Answer = boolean | null;
type Legs = Record<LegKey, Answer>;

interface Draft {
  id: string;
  connectionId: string;
  path: string;
  remoteTool: string;
  description: string;
  descriptionEdited: boolean;
  timeout: string;
  writes: boolean;
  legs: Legs;
  input: EditorState;
  /** `null`: no output schema. */
  output: EditorState | null;
}

function initialDraft(mode: DefinitionMode): Draft {
  const from = mode.kind === "version" ? mode.from : undefined;
  const prefill = mode.kind === "new" ? mode.prefill : undefined;
  return {
    id: prefill?.id ?? "",
    connectionId: from?.endpoint.connection_id ?? prefill?.connectionId ?? "",
    path: from?.path ?? "",
    remoteTool: from?.remote_tool ?? prefill?.remoteTool ?? "",
    description: from?.description ?? prefill?.description.slice(0, 1024) ?? "",
    descriptionEdited: from !== undefined,
    timeout: String(from?.timeout_s ?? TIMEOUT_DEFAULT_S),
    writes: from?.writes ?? false,
    // A new tool answers each leg itself; a new version starts from the answers it has.
    legs: {
      reads_private: from?.reads_private ?? null,
      reads_untrusted: from?.reads_untrusted ?? null,
      sends_out: from?.sends_out ?? null,
    },
    input: editorFor(from?.endpoint.kind === "mcp" ? null : from?.input_schema),
    output: from?.output_schema ? editorFor(from.output_schema) : null,
  };
}

type Errors = Partial<Record<FormField, string>> & Partial<Record<LegKey, string>>;

export interface DefinitionFormProps {
  mode: DefinitionMode;
  workspaceId: string;
  baseUrl?: string;
  onSaved: (version: ToolVersion) => void;
  onCancel: () => void;
}

/**
 * One form for "New tool" and "New version" (15.7). The connection decides the rest: an HTTP
 * tool has a path and schemas the author writes; an MCP tool names one of the server's tools and
 * takes its schemas from the server. The three legs are asked, never defaulted. Versions never
 * change, so saving always stores a new draft.
 */
export function DefinitionForm({
  mode,
  workspaceId,
  baseUrl,
  onSaved,
  onCancel,
}: DefinitionFormProps) {
  const uid = useId();
  const from = mode.kind === "version" ? mode.from : undefined;
  const [draft, setDraft] = useState<Draft>(() => initialDraft(mode));
  const [attempted, setAttempted] = useState(false);
  const [refused, setRefused] = useState<{ at: string; refusal: Refusal } | null>(null);

  const connections = useToolConnections(workspaceId, baseUrl);
  const connection = connections.data?.find((c) => c.connection_id === draft.connectionId);
  const kind = connection?.kind ?? from?.endpoint.kind ?? null;
  const remote = useRemoteTools(
    workspaceId,
    kind === "mcp" && draft.connectionId !== "" ? draft.connectionId : null,
    baseUrl,
  );
  const remoteTool = remote.data?.find((t) => t.name === draft.remoteTool);

  const create = useCreateTool(workspaceId, baseUrl);
  const addVersion = useAddToolVersion(
    workspaceId,
    mode.kind === "version" ? mode.toolId : "",
    baseUrl,
  );
  const pending = create.isPending || addVersion.isPending;

  const set = (change: Partial<Draft>) => setDraft((d) => ({ ...d, ...change }));
  const sendsOut = draft.writes ? true : draft.legs.sends_out;

  const input = useMemo(() => schemaOf(draft.input), [draft.input]);
  const output = useMemo(
    () => (draft.output === null ? null : schemaOf(draft.output)),
    [draft.output],
  );

  const errors = useMemo(() => {
    const found: Errors = {};
    if (mode.kind === "new" && !TOOL_ID_PATTERN.test(draft.id))
      found.id = "Use lower-case letters, digits and _, starting with a letter (48 at most).";
    if (draft.connectionId === "") found.connection = "Choose a connection.";
    if (kind === "mcp") {
      if (draft.remoteTool === "") found.remote_tool = "Choose one of the server's tools.";
    } else if (kind === null) {
      found.connection = "The connections are not loaded yet.";
    } else if (kind === "http") {
      if (!draft.path.startsWith("/")) found.path = "Start the path with /.";
      if (draft.description.trim() === "")
        found.description = "Say what the tool does and when to use it.";
      if ("error" in input) found.input_schema = input.error;
      if (output && "error" in output) found.output_schema = output.error;
    }
    const timeout = Number(draft.timeout);
    if (!/^\d+$/.test(draft.timeout.trim()) || timeout < 1 || timeout > TIMEOUT_MAX_S)
      found.timeout = `Use a whole number of seconds from 1 to ${TIMEOUT_MAX_S}.`;
    for (const leg of LEGS) {
      if (leg.key === "sends_out" && draft.writes) continue;
      if (draft.legs[leg.key] === null) found[leg.key] = "Answer yes or no.";
    }
    return found;
  }, [mode.kind, draft, kind, input, output]);

  const signature = JSON.stringify(draft);
  const server = refused && refused.at === signature ? refused.refusal : null;
  const shown = (field: FormField): string | null =>
    (attempted ? errors[field] : undefined) ?? (server?.field === field ? server.message : null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (pending) return;
    if (Object.keys(errors).length > 0) {
      setAttempted(true);
      return;
    }
    const legs = {
      reads_private: draft.legs.reads_private === true,
      reads_untrusted: draft.legs.reads_untrusted === true,
      sends_out: sendsOut === true,
    };
    const common = {
      connection_id: draft.connectionId,
      writes: draft.writes,
      timeout_s: Number(draft.timeout),
      ...legs,
    };
    const definition: ToolDefinition =
      kind === "mcp"
        ? {
            ...common,
            remote_tool: draft.remoteTool,
            description: draft.description.trim() || null,
          }
        : {
            ...common,
            path: draft.path,
            description: draft.description.trim(),
            input_schema: ("schema" in input ? input.schema : {}) as never,
            output_schema: (output && "schema" in output ? output.schema : null) as never,
          };
    try {
      const saved =
        mode.kind === "new"
          ? await create.mutateAsync({ toolId: draft.id, definition })
          : await addVersion.mutateAsync(definition);
      toast.success(`Saved version ${saved.version} of custom.${saved.tool_id} as a draft`);
      onSaved(saved);
    } catch (err) {
      setRefused({ at: signature, refusal: refusalOf(err) });
    }
  }

  const fixedConnection = mode.kind === "version" && from !== undefined;
  const listing = remote.isError ? listingProblem(remote.error) : null;
  const remoteName = remoteTool ?? undefined;
  const shownInput = remoteName?.input_schema ?? from?.input_schema;
  const shownOutput = remoteName ? remoteName.output_schema : from?.output_schema;

  return (
    <form onSubmit={onSubmit} noValidate className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
        {mode.kind === "new" ? (
          <Field data-invalid={shown("id") ? true : undefined}>
            <FieldLabel htmlFor={`${uid}-id`}>Tool id</FieldLabel>
            <Input
              id={`${uid}-id`}
              value={draft.id}
              maxLength={48}
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
              aria-invalid={shown("id") ? true : undefined}
              aria-describedby={`${uid}-id-help${shown("id") ? ` ${uid}-id-error` : ""}`}
              onChange={(e) => set({ id: e.target.value })}
            />
            <FieldDescription id={`${uid}-id-help`}>
              Nodes name it custom.{draft.id || "<id>"}. It cannot change.
            </FieldDescription>
            {shown("id") ? <FieldMessage id={`${uid}-id-error`}>{shown("id")}</FieldMessage> : null}
          </Field>
        ) : null}

        <Field data-invalid={shown("connection") ? true : undefined}>
          <FieldLabel htmlFor={`${uid}-connection`}>Connection</FieldLabel>
          <NativeSelect
            id={`${uid}-connection`}
            className="w-full"
            value={draft.connectionId}
            disabled={fixedConnection}
            aria-invalid={shown("connection") ? true : undefined}
            aria-describedby={shown("connection") ? `${uid}-connection-error` : undefined}
            onChange={(e) => set({ connectionId: e.target.value, remoteTool: "", path: "" })}
          >
            <NativeSelectOption value="">Choose a connection</NativeSelectOption>
            {fixedConnection && !connection && from ? (
              <NativeSelectOption value={from.endpoint.connection_id}>
                {from.endpoint.connection_id}
              </NativeSelectOption>
            ) : null}
            {(connections.data ?? []).map((c) => (
              <NativeSelectOption key={c.connection_id} value={c.connection_id}>
                {c.name} ({c.connection_id}, {c.kind === "mcp" ? "MCP" : "HTTP"})
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {fixedConnection ? (
            <FieldDescription>A tool keeps the connection it was created on.</FieldDescription>
          ) : null}
          {connections.isError ? (
            <FieldMessage id={`${uid}-connections-error`}>{connections.error.message}</FieldMessage>
          ) : connections.data?.length === 0 ? (
            <FieldDescription>Add a connection on the Tools page first.</FieldDescription>
          ) : null}
          {shown("connection") ? (
            <FieldMessage id={`${uid}-connection-error`}>{shown("connection")}</FieldMessage>
          ) : null}
        </Field>

        {kind === "http" ? (
          <Field data-invalid={shown("path") ? true : undefined}>
            <FieldLabel htmlFor={`${uid}-path`}>Path</FieldLabel>
            <Input
              id={`${uid}-path`}
              value={draft.path}
              autoComplete="off"
              spellCheck={false}
              placeholder="/owner"
              className="font-mono"
              aria-invalid={shown("path") ? true : undefined}
              aria-describedby={shown("path") ? `${uid}-path-error` : undefined}
              onChange={(e) => set({ path: e.target.value })}
            />
            <FieldDescription>
              Under the connection&apos;s base URL
              {connection ? (
                <>
                  {" "}
                  <span className="font-mono break-all">{connection.base_url}</span>
                </>
              ) : null}
              .
            </FieldDescription>
            {shown("path") ? (
              <FieldMessage id={`${uid}-path-error`}>{shown("path")}</FieldMessage>
            ) : null}
          </Field>
        ) : null}

        {kind === "mcp" ? (
          <Field data-invalid={shown("remote_tool") || listing ? true : undefined}>
            <FieldLabel htmlFor={`${uid}-remote`}>Server tool</FieldLabel>
            <div className="flex items-center gap-2">
              <NativeSelect
                id={`${uid}-remote`}
                className="w-full"
                value={draft.remoteTool}
                disabled={remote.isPending && remote.fetchStatus !== "idle"}
                aria-invalid={shown("remote_tool") || listing ? true : undefined}
                aria-describedby={
                  shown("remote_tool") || listing ? `${uid}-remote-error` : undefined
                }
                onChange={(e) => {
                  const picked = remote.data?.find((t) => t.name === e.target.value);
                  set({
                    remoteTool: e.target.value,
                    ...(draft.descriptionEdited || !picked
                      ? {}
                      : { description: (picked.description ?? "").slice(0, 1024) }),
                  });
                }}
              >
                <NativeSelectOption value="">
                  {remote.isPending && remote.fetchStatus !== "idle"
                    ? "Loading the server's tools…"
                    : "Choose a tool"}
                </NativeSelectOption>
                {draft.remoteTool !== "" && !remoteTool ? (
                  <NativeSelectOption value={draft.remoteTool}>
                    {draft.remoteTool}
                  </NativeSelectOption>
                ) : null}
                {(remote.data ?? []).map((t) => (
                  <NativeSelectOption key={t.name} value={t.name}>
                    {t.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
              {remote.isError ? (
                <Button type="button" variant="outline" onClick={() => void remote.refetch()}>
                  <RotateCwIcon aria-hidden="true" data-icon="inline-start" />
                  Retry
                </Button>
              ) : null}
            </div>
            {listing || shown("remote_tool") ? (
              <FieldMessage id={`${uid}-remote-error`}>
                {shown("remote_tool") ?? listing}
              </FieldMessage>
            ) : null}
          </Field>
        ) : null}

        {kind !== null ? (
          <Field data-invalid={shown("description") ? true : undefined}>
            <FieldLabel htmlFor={`${uid}-description`}>
              {kind === "mcp" ? "Description (optional)" : "Description"}
            </FieldLabel>
            <Textarea
              id={`${uid}-description`}
              rows={3}
              maxLength={1024}
              value={draft.description}
              aria-invalid={shown("description") ? true : undefined}
              aria-describedby={`${uid}-description-help${
                shown("description") ? ` ${uid}-description-error` : ""
              }`}
              onChange={(e) => set({ description: e.target.value, descriptionEdited: true })}
            />
            <FieldDescription id={`${uid}-description-help`}>
              {kind === "mcp"
                ? "What an agent reads to decide when to call it. Empty keeps the server's own."
                : "What an agent reads to decide when to call it."}
            </FieldDescription>
            {shown("description") ? (
              <FieldMessage id={`${uid}-description-error`}>{shown("description")}</FieldMessage>
            ) : null}
          </Field>
        ) : null}

        <div className="grid gap-4 sm:grid-cols-2">
          <Field data-invalid={shown("timeout") ? true : undefined}>
            <FieldLabel htmlFor={`${uid}-timeout`}>Timeout (seconds)</FieldLabel>
            <Input
              id={`${uid}-timeout`}
              inputMode="numeric"
              value={draft.timeout}
              autoComplete="off"
              className="w-24"
              aria-invalid={shown("timeout") ? true : undefined}
              aria-describedby={shown("timeout") ? `${uid}-timeout-error` : undefined}
              onChange={(e) => set({ timeout: e.target.value })}
            />
            {shown("timeout") ? (
              <FieldMessage id={`${uid}-timeout-error`}>{shown("timeout")}</FieldMessage>
            ) : null}
          </Field>
          <Field data-invalid={shown("writes") ? true : undefined}>
            <div className="flex items-center gap-2">
              <Switch
                id={`${uid}-writes`}
                checked={draft.writes}
                aria-describedby={`${uid}-writes-help`}
                onCheckedChange={(checked) => set({ writes: checked })}
              />
              <FieldLabel htmlFor={`${uid}-writes`}>Writes</FieldLabel>
            </div>
            <FieldDescription id={`${uid}-writes-help`}>
              It changes something outside the run.
              {draft.writes
                ? " A writing tool sends data out and runs only as a tool node after a gate."
                : ""}
            </FieldDescription>
            {shown("writes") ? (
              <FieldMessage id={`${uid}-writes-error`}>{shown("writes")}</FieldMessage>
            ) : null}
          </Field>
        </div>

        <section aria-labelledby={`${uid}-legs`} className="flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <h3 id={`${uid}-legs`} className="text-caption font-medium text-muted-foreground">
              What the tool does
            </h3>
            <p className="text-meta text-foreground-secondary">
              Answer each one. An agent that holds all three can leak private data.
            </p>
          </div>
          {LEGS.map((leg) => {
            const forced = leg.key === "sends_out" && draft.writes;
            return (
              <LegChoice
                key={leg.key}
                question={leg.question}
                help={forced ? "A writing tool always sends data out." : leg.help}
                value={forced ? true : draft.legs[leg.key]}
                disabled={forced}
                error={attempted ? (errors[leg.key] ?? null) : null}
                onChange={(answer) => set({ legs: { ...draft.legs, [leg.key]: answer } })}
              />
            );
          })}
        </section>

        {kind === "http" ? (
          <>
            <SchemaEditor
              label="Input schema"
              state={draft.input}
              onChange={(state) => set({ input: state })}
              error={shown("input_schema")}
              showProblems={attempted}
            />
            {draft.output === null ? (
              <div>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => set({ output: { mode: "builder", fields: [] } })}
                >
                  Add an output schema
                </Button>
              </div>
            ) : (
              <>
                <SchemaEditor
                  label="Output schema"
                  state={draft.output}
                  onChange={(state) => set({ output: state })}
                  error={shown("output_schema")}
                  showProblems={attempted}
                />
                <div>
                  <Button type="button" variant="ghost" onClick={() => set({ output: null })}>
                    Remove the output schema
                  </Button>
                </div>
              </>
            )}
          </>
        ) : null}

        {kind === "mcp" ? (
          <section className="flex flex-col gap-3" aria-label="Schemas from the server">
            <p className="text-meta text-foreground-secondary">
              The schemas come from the server and cannot be edited here.
            </p>
            <ReadOnlySchema label="Input schema" schema={shownInput} />
            {shownOutput ? <ReadOnlySchema label="Output schema" schema={shownOutput} /> : null}
          </section>
        ) : null}

        {server?.field === "form" ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{server.message}</AlertDescription>
          </Alert>
        ) : null}
      </div>
      <div className="flex flex-col gap-3 border-t p-4 sm:flex-row sm:items-center sm:justify-end">
        <p className="flex items-start gap-1.5 text-meta text-foreground-secondary sm:mr-auto">
          <InfoIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          <span>Versions never change: every save is a new draft version.</span>
        </p>
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" disabled={pending}>
          {pending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="animate-spin"
            />
          ) : null}
          {pending ? "Saving…" : "Save draft"}
        </Button>
      </div>
    </form>
  );
}

function ReadOnlySchema({
  label,
  schema,
}: {
  label: string;
  schema: Record<string, unknown> | null | undefined;
}) {
  return (
    <div className="flex flex-col gap-1">
      <h4 className="text-body font-medium text-foreground">{label}</h4>
      {schema ? (
        <JsonView value={schema} openDepth={1} />
      ) : (
        <p className="text-meta text-foreground-secondary">Choose a tool to see its schema.</p>
      )}
    </div>
  );
}

/** A required yes/no question: two real radios, neither checked until it is answered. */
function LegChoice({
  question,
  help,
  value,
  disabled,
  error,
  onChange,
}: {
  question: string;
  help: string;
  value: Answer;
  disabled?: boolean;
  error: string | null;
  onChange: (answer: boolean) => void;
}) {
  const id = useId();
  const choice = (answer: boolean, text: string): ReactNode => (
    <label
      className={cn(
        "flex h-9 min-w-16 cursor-pointer items-center justify-center rounded-md border border-border px-3 text-body text-muted-foreground hover:bg-surface-subtle",
        "has-[:checked]:border-primary has-[:checked]:bg-surface-subtle has-[:checked]:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
        "has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-70",
      )}
    >
      <input
        type="radio"
        name={id}
        checked={value === answer}
        disabled={disabled}
        aria-describedby={`${id}-help${error ? ` ${id}-error` : ""}`}
        onChange={() => onChange(answer)}
        className="sr-only"
      />
      {text}
    </label>
  );
  return (
    <fieldset
      className="flex flex-col gap-1.5"
      aria-invalid={error ? true : undefined}
      data-invalid={error ? true : undefined}
    >
      <legend className="mb-1 text-body font-medium text-foreground">{question}</legend>
      <div className="flex items-center gap-2">
        {choice(true, "Yes")}
        {choice(false, "No")}
      </div>
      <p id={`${id}-help`} className="text-meta text-foreground-secondary">
        {help}
      </p>
      {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
    </fieldset>
  );
}

/** The definition form in a side sheet (a full-height bottom sheet below 768 px). It is mounted
 * only while open, so each opening starts from the version it was given. */
export function DefinitionSheet({
  open,
  onOpenChange,
  title,
  description,
  ...form
}: Omit<DefinitionFormProps, "onCancel"> & {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
}) {
  const wide = useMediaQuery(MD_UP);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        size="md"
        className="gap-0 data-[side=bottom]:h-svh"
        data-testid="definition-sheet"
      >
        <SheetHeader className="border-b">
          <SheetTitle>{title}</SheetTitle>
          <SheetDescription>{description}</SheetDescription>
        </SheetHeader>
        <DefinitionForm {...form} onCancel={() => onOpenChange(false)} />
      </SheetContent>
    </Sheet>
  );
}

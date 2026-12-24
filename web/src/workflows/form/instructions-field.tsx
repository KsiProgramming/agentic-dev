"use client";

import type { FieldProps } from "@rjsf/utils";
import { CircleAlertIcon } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { apiBaseUrl } from "@/api/client";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { usePrompts, usePromptVersions, type PromptVersion } from "@/prompts/api";

import { pickerPlace } from "./picker-context";

const ARGUMENT_VALUE_MAX = 4000;

interface PromptRef {
  prompt: string;
  version: number;
  arguments?: Record<string, string>;
}

/** What the form around the field gives it: the step's two instruction values, and `set`, which
 * changes them as one edit. */
export interface InstructionsContext {
  instructions?: string;
  ref?: PromptRef;
  /** Not on a reviewer. */
  offerPrompt: boolean;
  set: (values: { instructions?: string; instructions_from?: PromptRef }) => void;
}

/** The text a run would use: the engine's one pass over the declared slots (15.9), except that a
 * required argument with no value keeps its slot, to show it is missing. */
export function filled(version: PromptVersion, values: Record<string, string>): string {
  const byName = new Map(version.arguments.map((a) => [a.name, a]));
  if (byName.size === 0) return version.text;
  const escaped = [...byName.keys()]
    .sort((a, b) => b.length - a.length)
    .map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const slots = new RegExp(`\\{\\{(${escaped.join("|")})\\}\\}`, "g");
  return version.text.replace(slots, (slot, name: string) =>
    Object.hasOwn(values, name) ? values[name] : byName.get(name)!.required ? slot : "",
  );
}

/** The values a version declares, of those the step has. */
function declared(version: PromptVersion, values: Record<string, string> = {}) {
  const names = new Set(version.arguments.map((a) => a.name));
  const kept = Object.entries(values).filter(([name]) => names.has(name));
  return kept.length > 0 ? Object.fromEntries(kept) : undefined;
}

function Problem({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="flex items-start gap-1 text-caption text-status-failed">
      <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
      <span className="min-w-0 break-words">{children}</span>
    </p>
  );
}

/**
 * An agent's instructions (15.9, `ui:field: instructions_from`): written here, or a published
 * version of a team prompt with a value for each of its arguments. Exactly one of the two is set.
 */
export function InstructionsField(props: FieldProps) {
  const { fieldPathId, disabled, readonly, rawErrors, registry } = props;
  const formContext = registry.formContext as { instructions?: InstructionsContext };
  const { instructions, ref, offerPrompt, set } = formContext.instructions!;
  const { workspaceId, baseUrl = apiBaseUrl() } = pickerPlace(registry.formContext);
  const locked = !!disabled || !!readonly;
  const id = useId();
  const textId = fieldPathId.$id.replace(/instructions_from$/, "instructions");

  const [picking, setPicking] = useState(false);
  // What was written before a prompt was chosen, to come back to.
  const [written, setWritten] = useState(instructions);
  const [cleared, setCleared] = useState(false);
  const team = ref !== undefined || picking;

  const prompts = usePrompts(workspaceId, baseUrl, team && workspaceId !== "");
  const versions = usePromptVersions(
    workspaceId,
    ref?.prompt ?? "",
    baseUrl,
    ref !== undefined && workspaceId !== "",
  );
  const pinned = versions.data?.find((v) => v.version === ref?.version);
  const published = (versions.data ?? []).filter((v) => v.published);
  const latest = published[0];
  const offered = (prompts.data ?? []).filter((p) => p.published_version !== null);

  function moveTo(version: PromptVersion) {
    set({
      instructions_from: {
        prompt: ref!.prompt,
        version: version.version,
        arguments: declared(version, ref!.arguments),
      },
    });
  }

  function toWritten() {
    setCleared(false);
    if (!ref) return setPicking(false);
    const text = written || (pinned ? filled(pinned, ref.arguments ?? {}) : "");
    // With nothing to write (the version is not loaded) the prompt stays: a step needs one.
    if (!text) return;
    setPicking(false);
    set({ instructions: text, instructions_from: undefined });
  }

  function choose(promptId: string) {
    const prompt = offered.find((p) => p.id === promptId);
    if (!prompt) return;
    if (instructions) setWritten(instructions);
    setCleared(false);
    setPicking(false);
    set({
      instructions: undefined,
      instructions_from: { prompt: prompt.id, version: prompt.published_version! },
    });
  }

  const source = (value: boolean, label: string) => (
    <label className="flex items-center gap-1.5 text-meta">
      <input
        type="radio"
        name={`${id}-source`}
        checked={team === value}
        disabled={locked}
        onChange={() => (value ? setPicking(true) : toWritten())}
        className="accent-primary"
      />
      {label}
    </label>
  );

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Label htmlFor={team ? `${id}-prompt` : textId} className="text-meta font-medium">
        Instructions
      </Label>
      {offerPrompt || team ? (
        <fieldset className="flex flex-wrap gap-4">
          <legend className="sr-only">Source</legend>
          {source(false, "Written here")}
          {source(true, "Team prompt")}
        </fieldset>
      ) : null}
      {!team ? (
        <>
          <Textarea
            id={textId}
            rows={5}
            value={cleared ? "" : (instructions ?? "")}
            readOnly={locked}
            aria-invalid={cleared || undefined}
            onChange={(e) => {
              const text = e.target.value;
              // An empty text is kept out of the spec: a step needs instructions.
              setCleared(text === "");
              if (text !== "") set({ instructions: text });
            }}
          />
          {cleared ? <Problem>Instructions are required.</Problem> : null}
        </>
      ) : prompts.isError ? (
        <ErrorState message={prompts.error.message} onRetry={() => void prompts.refetch()} />
      ) : prompts.isPending ? (
        <LoadingState rows={2} label="Loading team prompts…" />
      ) : (
        <div className="flex min-w-0 flex-col gap-3">
          {offered.length === 0 && !ref ? (
            <p className="text-meta text-foreground-secondary">
              No published team prompt yet. Capture one from an MCP server on the{" "}
              <Link href="/tools?tab=prompts" className="underline underline-offset-2">
                Tools page
              </Link>
              .
            </p>
          ) : (
            <NativeSelect
              id={`${id}-prompt`}
              aria-label="Prompt"
              className="w-full"
              value={ref?.prompt ?? ""}
              disabled={locked}
              onChange={(e) => choose(e.target.value)}
            >
              <NativeSelectOption value="">Choose a prompt</NativeSelectOption>
              {ref && !offered.some((p) => p.id === ref.prompt) ? (
                <NativeSelectOption value={ref.prompt}>{ref.prompt}</NativeSelectOption>
              ) : null}
              {offered.map((p) => (
                <NativeSelectOption key={p.id} value={p.id}>
                  {p.id}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          )}
          {!ref ? null : versions.isError ? (
            <ErrorState message={versions.error.message} onRetry={() => void versions.refetch()} />
          ) : versions.isPending ? (
            <LoadingState rows={2} label="Loading versions…" />
          ) : (
            <>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor={`${id}-version`} className="text-meta">
                  Version
                </Label>
                <NativeSelect
                  id={`${id}-version`}
                  className="w-full"
                  value={String(ref.version)}
                  disabled={locked}
                  onChange={(e) => {
                    const next = published.find((v) => String(v.version) === e.target.value);
                    if (next) moveTo(next);
                  }}
                >
                  {published.some((v) => v.version === ref.version) ? null : (
                    <NativeSelectOption value={String(ref.version)}>
                      v{ref.version} (not published)
                    </NativeSelectOption>
                  )}
                  {published.map((v) => (
                    <NativeSelectOption key={v.version} value={String(v.version)}>
                      v{v.version}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </div>
              {latest && latest.version > ref.version && !locked ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-caption text-foreground-secondary tabular-nums">
                    {`v${ref.version} pinned · v${latest.version} available`}
                  </p>
                  <Button type="button" size="sm" variant="outline" onClick={() => moveTo(latest)}>
                    {`Use v${latest.version}`}
                  </Button>
                </div>
              ) : null}
              {!pinned ? <Problem>The prompt has no version {ref.version}.</Problem> : null}
              {pinned?.arguments.map((argument) => {
                const value = ref.arguments?.[argument.name] ?? "";
                const inputId = `${id}-arg-${argument.name}`;
                return (
                  <div key={argument.name} className="flex flex-col gap-1.5">
                    <Label htmlFor={inputId} className="text-meta">
                      <span className="font-mono break-all">{argument.name}</span>
                      <span className="font-normal text-muted-foreground">
                        {argument.required ? "Required" : "Optional"}
                      </span>
                    </Label>
                    <Textarea
                      id={inputId}
                      rows={2}
                      value={value}
                      maxLength={ARGUMENT_VALUE_MAX}
                      readOnly={locked}
                      required={argument.required}
                      aria-invalid={(argument.required && value === "") || undefined}
                      onChange={(e) => {
                        const next = { ...ref.arguments, [argument.name]: e.target.value };
                        if (e.target.value === "") delete next[argument.name];
                        set({
                          instructions_from: {
                            ...ref,
                            arguments: Object.keys(next).length > 0 ? next : undefined,
                          },
                        });
                      }}
                    />
                    {argument.description ? (
                      <p className="text-caption break-words text-foreground-secondary">
                        {argument.description}
                      </p>
                    ) : null}
                  </div>
                );
              })}
              {pinned ? (
                <section aria-label="Preview" className="flex min-w-0 flex-col gap-1">
                  <h3 className="text-caption font-medium text-muted-foreground">Preview</h3>
                  <p
                    tabIndex={0}
                    className="max-h-64 overflow-y-auto rounded-md border bg-surface-subtle p-2 text-meta break-words whitespace-pre-wrap"
                  >
                    {filled(pinned, ref.arguments ?? {})}
                  </p>
                </section>
              ) : null}
            </>
          )}
        </div>
      )}
      {rawErrors?.length ? <Problem>{rawErrors[0]}</Problem> : null}
    </div>
  );
}

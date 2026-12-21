"use client";

import { PlusIcon, Trash2Icon, XIcon } from "lucide-react";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { FieldMessage } from "@/forms/schema-form/schema-fields";

import {
  FIELD_TYPES,
  MAX_FIELDS,
  fieldProblems,
  fromSchema,
  newField,
  toSchema,
  withinSizeCap,
  type BuilderField,
  type FieldType,
  type Schema,
} from "./schema-builder";

/**
 * A schema as the author edits it (15.7): a list of fields (the field builder) or its JSON text
 * ("Edit as JSON", the escape hatch). A schema the builder cannot edit opens in JSON, with the
 * reason; going back to the builder re-reads the text and stays on JSON when it cannot be
 * written by the builder.
 */
export type EditorState =
  | { mode: "builder"; fields: BuilderField[] }
  | { mode: "json"; text: string; reason: string | null };

const pretty = (schema: unknown) => JSON.stringify(schema, null, 2);

/** The editor for an existing schema: the builder when it can edit it, else JSON and why not. */
export function editorFor(schema: Schema | null | undefined): EditorState {
  if (schema === null || schema === undefined) return { mode: "builder", fields: [] };
  const opened = fromSchema(schema);
  if ("fields" in opened) return { mode: "builder", fields: opened.fields };
  return {
    mode: "json",
    text: pretty(schema),
    reason: `The field builder cannot edit this schema: ${opened.unsupported}.`,
  };
}

/** The schema an editor holds, or what stops it. Row problems are shown on their rows. */
export function schemaOf(state: EditorState): { schema: Schema } | { error: string } {
  if (state.mode === "builder") {
    const made = toSchema(state.fields);
    if ("problems" in made) return { error: "Fix the fields marked below." };
    if (!withinSizeCap(made.schema)) return { error: "The schema is larger than 16 KB." };
    return { schema: made.schema };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(state.text);
  } catch {
    return { error: "This is not valid JSON." };
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))
    return { error: "The root of the schema must be a JSON object." };
  if (!withinSizeCap(parsed as Schema)) return { error: "The schema is larger than 16 KB." };
  return { schema: parsed as Schema };
}

export function SchemaEditor({
  label,
  state,
  onChange,
  error,
  showProblems,
}: {
  label: string;
  state: EditorState;
  onChange: (state: EditorState) => void;
  /** A refusal of the whole schema (the server's, or its JSON), shown under the editor. */
  error?: string | null;
  /** Show the problems of untouched rows too (after a first attempt to save). */
  showProblems: boolean;
}) {
  const id = useId();
  const [notice, setNotice] = useState<string | null>(null);

  function toJson() {
    if (state.mode !== "builder") return;
    const made = toSchema(state.fields);
    if ("problems" in made) {
      setNotice("Fix the fields marked below before editing as JSON.");
      return;
    }
    setNotice(null);
    onChange({ mode: "json", text: pretty(made.schema), reason: null });
  }

  function toBuilder() {
    if (state.mode !== "json") return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(state.text);
    } catch {
      setNotice("This is not valid JSON, so the field builder cannot open it.");
      return;
    }
    const opened = fromSchema(parsed);
    if ("unsupported" in opened) {
      setNotice(`The field builder cannot edit this schema: ${opened.unsupported}.`);
      return;
    }
    setNotice(null);
    onChange({ mode: "builder", fields: opened.fields });
  }

  return (
    <div className="flex flex-col gap-3" data-testid={`schema-editor-${label}`}>
      <div className="flex items-center justify-between gap-2">
        <h4 id={`${id}-title`} className="text-body font-medium text-foreground">
          {label}
        </h4>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={state.mode === "builder" ? toJson : toBuilder}
        >
          {state.mode === "builder" ? "Edit as JSON" : "Use the field builder"}
        </Button>
      </div>
      {state.mode === "json" ? (
        <>
          {state.reason ? (
            <p className="text-meta text-foreground-secondary">{state.reason}</p>
          ) : null}
          <Textarea
            aria-label={`${label} as JSON`}
            aria-invalid={error ? true : undefined}
            value={state.text}
            rows={10}
            spellCheck={false}
            className="font-mono"
            onChange={(e) => {
              setNotice(null);
              onChange({ ...state, text: e.target.value });
            }}
          />
        </>
      ) : (
        <Fields
          label={label}
          fields={state.fields}
          showProblems={showProblems}
          onChange={(fields) => onChange({ mode: "builder", fields })}
        />
      )}
      {notice ? (
        <p role="status" className="text-meta text-foreground-secondary">
          {notice}
        </p>
      ) : null}
      {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
    </div>
  );
}

function Fields({
  label,
  fields,
  showProblems,
  onChange,
}: {
  label: string;
  fields: BuilderField[];
  showProblems: boolean;
  onChange: (fields: BuilderField[]) => void;
}) {
  const problems = fieldProblems(fields);
  const patch = (key: string, change: Partial<BuilderField>) =>
    onChange(fields.map((f) => (f.key === key ? { ...f, ...change } : f)));
  return (
    <div className="flex flex-col gap-3">
      {fields.length === 0 ? (
        <p className="text-meta text-foreground-secondary">
          No fields: the tool takes no arguments.
        </p>
      ) : null}
      {fields.map((field, index) => (
        <FieldRow
          key={field.key}
          n={index + 1}
          label={label}
          field={field}
          problem={showProblems || field.name.trim() !== "" ? (problems[field.key] ?? null) : null}
          onChange={(change) => patch(field.key, change)}
          onRemove={() => onChange(fields.filter((f) => f.key !== field.key))}
        />
      ))}
      <div>
        <Button
          type="button"
          variant="outline"
          disabled={fields.length >= MAX_FIELDS}
          onClick={() => onChange([...fields, newField()])}
        >
          <PlusIcon aria-hidden="true" data-icon="inline-start" />
          Add field
        </Button>
      </div>
    </div>
  );
}

function FieldRow({
  n,
  label,
  field,
  problem,
  onChange,
  onRemove,
}: {
  n: number;
  label: string;
  field: BuilderField;
  problem: string | null;
  onChange: (change: Partial<BuilderField>) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const name = `${label}, field ${n}`;
  return (
    <div
      role="group"
      aria-label={name}
      className="flex flex-col gap-2 rounded-lg border border-border p-3"
    >
      <div className="grid gap-2 sm:grid-cols-[1fr_12rem_auto]">
        <Input
          aria-label={`Field ${n} name`}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? `${id}-problem` : undefined}
          value={field.name}
          maxLength={64}
          autoComplete="off"
          spellCheck={false}
          placeholder="Name"
          className="font-mono"
          onChange={(e) => onChange({ name: e.target.value })}
        />
        <NativeSelect
          className="w-full"
          aria-label={`Field ${n} type`}
          value={field.type}
          onChange={(e) => {
            const type = e.target.value as FieldType;
            onChange({
              type,
              options: type === "choice" && field.options.length === 0 ? [""] : field.options,
            });
          }}
        >
          {FIELD_TYPES.map((t) => (
            <NativeSelectOption key={t.value} value={t.value}>
              {t.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={`Remove field ${n}`}
          onClick={onRemove}
        >
          <Trash2Icon aria-hidden="true" />
        </Button>
      </div>
      <Input
        aria-label={`Field ${n} description`}
        value={field.description}
        autoComplete="off"
        placeholder="Description (what to put here)"
        onChange={(e) => onChange({ description: e.target.value })}
      />
      <div className="flex items-center gap-2">
        <Checkbox
          id={`${id}-required`}
          checked={field.required}
          onCheckedChange={(checked) => onChange({ required: checked === true })}
        />
        <label htmlFor={`${id}-required`} className="text-body text-foreground">
          <span className="sr-only">Field {n}: </span>Required
        </label>
      </div>
      {field.type === "choice" ? (
        <div className="flex flex-col gap-2">
          <p className="text-caption font-medium text-muted-foreground">Options</p>
          {field.options.map((option, i) => (
            <div key={i} className="flex items-center gap-2">
              <Input
                aria-label={`Field ${n} option ${i + 1}`}
                value={option}
                autoComplete="off"
                onChange={(e) =>
                  onChange({ options: field.options.map((o, j) => (j === i ? e.target.value : o)) })
                }
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={`Remove option ${i + 1} of field ${n}`}
                onClick={() => onChange({ options: field.options.filter((_, j) => j !== i) })}
              >
                <XIcon aria-hidden="true" />
              </Button>
            </div>
          ))}
          <div>
            <Button
              type="button"
              variant="outline"
              onClick={() => onChange({ options: [...field.options, ""] })}
            >
              <PlusIcon aria-hidden="true" data-icon="inline-start" />
              Add option
            </Button>
          </div>
        </div>
      ) : null}
      {problem ? <FieldMessage id={`${id}-problem`}>{problem}</FieldMessage> : null}
    </div>
  );
}

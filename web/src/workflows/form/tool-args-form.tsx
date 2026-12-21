"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useMemo, useRef } from "react";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";

import { SchemaFields } from "@/forms/schema-form/schema-fields";
import {
  defaultValues,
  toParameters,
  toZod,
  type FieldSpec,
  type FormValues,
} from "@/forms/schema-form/schema";

/** `args` as the form's values: text for every field but a yes/no, one list item per line. */
function valuesOf(fields: FieldSpec[], args: Record<string, unknown>): FormValues {
  const values = defaultValues(fields);
  for (const f of fields) {
    const v = args[f.name];
    if (v === undefined || v === null) continue;
    if (f.kind === "boolean") values[f.name] = v === true;
    else if (Array.isArray(v)) values[f.name] = v.map(String).join("\n");
    else values[f.name] = String(v);
  }
  return values;
}

/**
 * A custom tool's `args` (15.7) drawn from the input schema of the version the workflow pins: the
 * same fields the Test panel shows. Each valid change is passed up as the whole arguments object;
 * an invalid one is shown on its field and kept out of the spec.
 */
export function ToolArgsForm({
  fields,
  args,
  disabled,
  onChange,
}: {
  fields: FieldSpec[];
  args: Record<string, unknown>;
  disabled?: boolean;
  onChange: (args: Record<string, unknown> | undefined) => void;
}) {
  const schema = useMemo(() => z.object({ args: toZod(fields) }), [fields]);
  const form = useForm<{ args: FormValues }>({
    resolver: zodResolver(schema),
    defaultValues: { args: valuesOf(fields, args) },
    mode: "onChange",
  });
  // What was last passed up: a new `onChange` identity alone must not send it again.
  const sent = useRef(JSON.stringify(toParameters(fields, valuesOf(fields, args))));
  const watched = useWatch({ control: form.control, name: "args" });
  useEffect(() => {
    const parsed = schema.safeParse({ args: watched });
    if (!parsed.success) return;
    const next = toParameters(fields, parsed.data.args);
    const key = JSON.stringify(next);
    if (key === sent.current) return;
    sent.current = key;
    onChange(Object.keys(next).length > 0 ? next : undefined);
  }, [watched, schema, fields, onChange]);

  if (fields.length === 0) {
    return <p className="text-meta text-foreground-secondary">This tool takes no arguments.</p>;
  }
  return <SchemaFields fields={fields} control={form.control} prefix="args" disabled={disabled} />;
}

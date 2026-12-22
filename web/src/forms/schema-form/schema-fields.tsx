"use client";

import {
  CheckIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  InfoIcon,
  PlusIcon,
  Trash2Icon,
} from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import {
  get,
  useController,
  useFieldArray,
  useFormState,
  useWatch,
  type Control,
  type FieldValues,
} from "react-hook-form";

import { InlineMarkup } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { useClipped } from "@/components/use-clipped";

import { defaultValue, listItems, rawOf, type FieldSpec, type FormValue } from "./schema";

/** With more optional fields than this, they sit under "Optional fields (N)". */
const OPTIONAL_SHOWN = 4;

/** A field's error under it, with an icon, announced when it appears. */
export function FieldMessage({ id, children }: { id: string; children: ReactNode }) {
  return (
    <p id={id} role="alert" className="flex items-start gap-1.5 text-caption text-status-failed">
      <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
      <span>{children}</span>
    </p>
  );
}

/** Puts the keyboard on the first field with an error, once what hides it has opened. */
export function focusFirstError(form: HTMLElement | null) {
  setTimeout(() => {
    form?.querySelector<HTMLElement>('[aria-invalid="true"], [data-focus-error]')?.focus();
  }, 0);
}

/** Puts the keyboard on the first field a server's message mentions. */
export function focusFirstMentioned(form: HTMLElement | null) {
  setTimeout(() => form?.querySelector<HTMLElement>("[data-mentioned]")?.focus(), 0);
}

/** Said of a field the server's error names. Not that its value is wrong. */
function Mention({ id }: { id: string }) {
  return (
    <p id={id} className="flex items-start gap-1.5 text-caption text-foreground">
      <InfoIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
      <span>The server&apos;s message mentions this field.</span>
    </p>
  );
}

type AnyControl = Control<FieldValues>;

interface Props<S extends FieldSpec = FieldSpec> {
  spec: S;
  /** Where the value lives in the form. */
  path: string;
  control: AnyControl;
  disabled?: boolean;
  /** The server's last error names this field. */
  mentioned?: boolean;
}

type Of<K extends FieldSpec["kind"]> = Extract<FieldSpec, { kind: K }>;

// A field of a "one of these" group is not called optional: the group says what is needed.
const labelOf = (spec: FieldSpec) =>
  spec.required || spec.oneOf !== undefined ? spec.label : `${spec.label} (optional)`;

/** A field's help: the server's description, and what the form itself says of the value, which
 * is never cut off with it. */
interface Helping {
  text?: string;
  after?: string;
  /** The field's label, for the name of its "More". */
  of?: string;
}

function helpOf(spec: FieldSpec): Helping | undefined {
  const after = [
    spec.kind === "string-list" || spec.kind === "number-list" ? "One per line." : undefined,
    spec.kind === "string" && spec.format && !INPUT_TYPES[spec.format]
      ? `Format: ${spec.format}.`
      : undefined,
    spec.kind === "string" && spec.format === "date-time"
      ? "Sent with your time zone's offset."
      : undefined,
    spec.note,
  ]
    .filter(Boolean)
    .join(" ");
  return spec.description || after
    ? { text: spec.description, after: after || undefined, of: spec.label }
    : undefined;
}

/** The native input of a string format. Any other format is plain text that names it. */
const INPUT_TYPES: Record<string, string> = {
  date: "date",
  "date-time": "datetime-local",
  time: "time",
  email: "email",
  uri: "url",
};

/** Help longer than this shows its first two lines until asked for. */
const LONG_HELP = 160;

function Help({
  id,
  children,
  after,
  of,
}: {
  id?: string;
  children?: string;
  after?: string;
  of?: string;
}) {
  const [open, setOpen] = useState(false);
  const long = (children?.length ?? 0) > LONG_HELP;
  const [box, clipped] = useClipped<HTMLSpanElement>(open, long);
  if (!children && !after) return null;
  const words = children ? <InlineMarkup text={children} /> : null;
  return (
    <div className="flex min-w-0 flex-col items-start gap-0.5">
      <FieldDescription id={id} className="whitespace-pre-line">
        {long ? (
          // Cut for the eye only: a screen reader is given all of it.
          <span ref={box} className={open ? "block" : "line-clamp-2"}>
            {words}
          </span>
        ) : (
          words
        )}
        {after ? (
          <span className={children ? (long ? "block" : undefined) : undefined}>
            {children && !long ? " " : null}
            {after}
          </span>
        ) : null}
      </FieldDescription>
      {long && clipped ? (
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-6 p-0 text-caption"
          aria-label={`${open ? "Less" : "More"}${of ? ` about ${of}` : ""}`}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? "Less" : "More"}
        </Button>
      ) : null}
    </div>
  );
}

/** The server's example values for a list, each added or taken out with a click. */
function Suggestions({
  id,
  labelId,
  values,
  text,
  max,
  disabled,
  onChange,
}: {
  id: string;
  labelId: string;
  values: string[];
  text: string;
  max?: number;
  disabled?: boolean;
  onChange: (text: string) => void;
}) {
  const lines = listItems(text);
  const full = max !== undefined && lines.length >= max;
  return (
    <div
      role="group"
      aria-labelledby={`${labelId} ${id}`}
      className="flex min-w-0 flex-wrap items-center gap-1.5"
    >
      <span id={id} className="text-caption text-muted-foreground">
        Examples from the server
      </span>
      {values.map((value) => {
        const on = lines.includes(value);
        return (
          <Button
            key={value}
            type="button"
            variant={on ? "default" : "outline"}
            size="sm"
            aria-pressed={on}
            disabled={disabled || (full && !on)}
            className="h-auto max-w-full py-1 whitespace-normal"
            onClick={() =>
              onChange((on ? lines.filter((l) => l !== value) : [...lines, value]).join("\n"))
            }
          >
            {on ? <CheckIcon aria-hidden="true" data-icon="inline-start" /> : null}
            <span className="min-w-0 font-mono break-all">{value}</span>
          </Button>
        );
      })}
    </div>
  );
}

/** A field's control with its aria wiring, label, help and error. */
function Leaf({ spec, path, control, disabled, mentioned }: Props) {
  const id = useId();
  const helpId = `${id}-help`;
  const mentionId = `${id}-mention`;
  const errorId = `${id}-error`;
  const {
    field: { ref, ...field },
    fieldState,
  } = useController({ name: path, control });
  const help = helpOf(spec);
  const invalid = fieldState.error !== undefined;
  const describedBy = [mentioned ? mentionId : null, help ? helpId : null, invalid ? errorId : null]
    .filter(Boolean)
    .join(" ");
  const aria = {
    id,
    "aria-invalid": invalid || undefined,
    "aria-describedby": describedBy || undefined,
    "data-mentioned": mentioned || undefined,
  };
  const mention = mentioned ? <Mention id={mentionId} /> : null;
  const error = fieldState.error?.message ? (
    <FieldMessage id={errorId}>{fieldState.error.message}</FieldMessage>
  ) : null;

  if (spec.kind === "boolean" && !spec.unsettable) {
    return (
      <Field orientation="horizontal" data-invalid={invalid || undefined}>
        <Checkbox
          {...aria}
          ref={ref}
          name={field.name}
          checked={field.value === true}
          onCheckedChange={(checked) => field.onChange(checked === true)}
          onBlur={field.onBlur}
          disabled={disabled}
        />
        <FieldContent>
          <FieldLabel htmlFor={id}>{spec.label}</FieldLabel>
          {mention}
          <Help id={helpId} after={help?.after} of={help?.of}>
            {help?.text}
          </Help>
          {error}
        </FieldContent>
      </Field>
    );
  }

  const value = typeof field.value === "string" ? field.value : "";
  if (spec.kind === "enum-list") {
    // One checkbox per option; the value holds the checked ones, one per line.
    const picked = new Set(value.split("\n").filter(Boolean));
    const toggle = (option: string, on: boolean) => {
      const next = new Set(picked);
      if (on) next.add(option);
      else next.delete(option);
      field.onChange(spec.options.filter((o) => next.has(o)).join("\n"));
    };
    return (
      <FieldSet data-invalid={invalid || undefined} aria-describedby={describedBy || undefined}>
        <FieldLegend variant="label">{labelOf(spec)}</FieldLegend>
        {mention}
        <Help id={helpId} after={help?.after} of={help?.of}>
          {help?.text}
        </Help>
        <div className="grid gap-2 sm:grid-cols-2">
          {spec.options.map((option, i) => {
            const optionId = `${id}-${i}`;
            return (
              <Field key={option} orientation="horizontal">
                <Checkbox
                  id={optionId}
                  ref={i === 0 ? ref : undefined}
                  data-mentioned={(mentioned && i === 0) || undefined}
                  aria-describedby={mentioned && i === 0 ? mentionId : undefined}
                  name={field.name}
                  aria-invalid={invalid || undefined}
                  checked={picked.has(option)}
                  onCheckedChange={(checked) => toggle(option, checked === true)}
                  onBlur={field.onBlur}
                  disabled={disabled}
                />
                <FieldLabel htmlFor={optionId} className="font-normal">
                  {option}
                </FieldLabel>
              </Field>
            );
          })}
        </div>
        {error}
      </FieldSet>
    );
  }

  const shared = {
    ...aria,
    ref,
    name: field.name,
    value,
    onBlur: field.onBlur,
    disabled,
  };
  const change = (e: { target: { value: string } }) => field.onChange(e.target.value);
  let input: ReactNode;
  if (spec.kind === "enum" || spec.kind === "boolean") {
    input = (
      <NativeSelect {...shared} onChange={change}>
        {spec.kind === "boolean" ? (
          <>
            <NativeSelectOption value="">Not set</NativeSelectOption>
            <NativeSelectOption value="true">Yes</NativeSelectOption>
            <NativeSelectOption value="false">No</NativeSelectOption>
          </>
        ) : (
          <>
            {spec.required && !spec.nullable ? null : (
              <NativeSelectOption value="">{spec.tool ? "Not set" : "Default"}</NativeSelectOption>
            )}
            {spec.required && !spec.nullable && !spec.options.includes(value) ? (
              <NativeSelectOption value="">Pick one</NativeSelectOption>
            ) : null}
            {spec.options.map((option) => (
              <NativeSelectOption key={option} value={option}>
                {option}
              </NativeSelectOption>
            ))}
          </>
        )}
      </NativeSelect>
    );
  } else if (
    spec.kind === "string-list" ||
    spec.kind === "number-list" ||
    (spec.kind === "string" && spec.multiline)
  ) {
    input = (
      <Textarea
        {...shared}
        onChange={change}
        rows={3}
        placeholder={spec.example}
        className={spec.kind === "string" ? undefined : "font-mono"}
      />
    );
  } else if (spec.kind === "integer" || spec.kind === "number") {
    input = (
      <Input
        {...shared}
        onChange={change}
        type="number"
        inputMode={spec.kind === "integer" ? "numeric" : "decimal"}
        step={spec.kind === "integer" ? 1 : "any"}
        min={spec.minimum}
        max={spec.maximum}
        placeholder={spec.example}
        className="w-40"
      />
    );
  } else {
    const format = spec.kind === "string" ? spec.format : undefined;
    input = (
      <Input
        {...shared}
        onChange={change}
        type={format ? (INPUT_TYPES[format] ?? "text") : "text"}
        placeholder={spec.example}
        autoComplete="off"
        className={format === "date" || format === "time" ? "w-44" : undefined}
      />
    );
  }
  return (
    <Field data-invalid={invalid || undefined}>
      <FieldLabel id={`${id}-label`} htmlFor={id}>
        {labelOf(spec)}
      </FieldLabel>
      {input}
      {mention}
      {spec.kind === "string-list" && spec.suggestions ? (
        <Suggestions
          id={`${id}-examples`}
          labelId={`${id}-label`}
          values={spec.suggestions}
          text={value}
          max={spec.maxItems}
          disabled={disabled}
          onChange={field.onChange}
        />
      ) : null}
      <Help id={helpId} after={help?.after} of={help?.of}>
        {help?.text}
      </Help>
      {error}
    </Field>
  );
}

/** One value typed as JSON: its schema cannot be drawn, or a saved value does not fit it. */
function JsonInput({ spec, path, control, disabled, reason }: Props & { reason: string }) {
  const id = useId();
  const {
    field: { ref, ...field },
    fieldState,
  } = useController({ name: path, control });
  const help = { text: spec.description, after: `Typed as JSON: ${reason}.` };
  const invalid = fieldState.error !== undefined;
  return (
    <Field data-invalid={invalid || undefined}>
      <FieldLabel htmlFor={id}>{labelOf(spec)}</FieldLabel>
      <Textarea
        id={id}
        ref={ref}
        name={field.name}
        rows={4}
        spellCheck={false}
        className="font-mono"
        value={typeof field.value === "string" ? field.value : ""}
        aria-invalid={invalid || undefined}
        aria-describedby={[`${id}-help`, invalid ? `${id}-error` : ""].join(" ").trim()}
        onChange={(e) => field.onChange(e.target.value)}
        onBlur={field.onBlur}
        disabled={disabled}
      />
      <Help id={`${id}-help`} after={help.after} of={spec.label}>
        {help.text}
      </Help>
      {fieldState.error?.message ? (
        <FieldMessage id={`${id}-error`}>{fieldState.error.message}</FieldMessage>
      ) : null}
    </Field>
  );
}

/** An error of a whole group or list ("Add at least 2."). */
function SelfError({ path, control }: { path: string; control: AnyControl }) {
  const id = useId();
  const { fieldState } = useController({ name: `${path}.self`, control });
  return fieldState.error?.message ? (
    <div tabIndex={-1} data-focus-error>
      <FieldMessage id={id}>{fieldState.error.message}</FieldMessage>
    </div>
  ) : null;
}

const BOX = "min-w-0 gap-3 rounded-md border border-border p-3";

/** A nested object. An optional one is off until added, so its required fields block nothing. */
function Group({ spec, path, control, disabled }: Props<Of<"group">>) {
  const { field } = useController({ name: `${path}.on`, control });
  const on = spec.required || field.value === true;
  const box = useRef<HTMLFieldSetElement>(null);
  const add = useRef<HTMLButtonElement>(null);
  const moved = useRef(false);
  useEffect(() => {
    if (!moved.current) return;
    moved.current = false;
    if (on) box.current?.querySelector<HTMLElement>("input, select, textarea, button")?.focus();
    else add.current?.focus();
  }, [on]);
  const toggle = (next: boolean) => {
    moved.current = true;
    field.onChange(next);
  };

  if (!on) {
    return (
      <div className="flex flex-col items-start gap-1">
        <Button
          ref={add}
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => toggle(true)}
        >
          <PlusIcon aria-hidden="true" data-icon="inline-start" />
          Add {spec.label}
        </Button>
        <Help>{spec.description}</Help>
      </div>
    );
  }
  return (
    <FieldSet ref={box} className={BOX}>
      <FieldLegend variant="label" className="px-1">
        {labelOf(spec)}
      </FieldLegend>
      <Help>{spec.description}</Help>
      <Fields fields={spec.fields} prefix={path} control={control} disabled={disabled} />
      {spec.required ? null : (
        <div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={disabled}
            onClick={() => toggle(false)}
          >
            <Trash2Icon aria-hidden="true" data-icon="inline-start" />
            Remove {spec.label}
          </Button>
        </div>
      )}
    </FieldSet>
  );
}

/** Repeatable items: a list of objects, lists or anything else, and a map's name and value. */
function Repeated({ spec, path, control, disabled }: Props<Of<"list"> | Of<"map">>) {
  const { fields, append, remove } = useFieldArray({ name: `${path}.items`, control });
  const add = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLFieldSetElement>(null);
  const max = spec.kind === "list" ? spec.maxItems : undefined;
  return (
    <FieldSet ref={box} tabIndex={-1} className={BOX}>
      <FieldLegend variant="label" className="px-1">
        {labelOf(spec)}
      </FieldLegend>
      <Help>{spec.description}</Help>
      {fields.map((row, i) => {
        const name = `${spec.label} ${i + 1}`;
        const item = { ...spec.item, label: spec.kind === "map" ? "Value" : name };
        return (
          <div key={row.id} className="flex min-w-0 flex-col gap-2 border-b border-divider pb-3">
            {spec.kind === "map" ? (
              <Leaf
                spec={{
                  kind: "string",
                  name: "k",
                  key: "k",
                  label: "Name",
                  required: true,
                  multiline: false,
                }}
                path={`${path}.items.${i}.k`}
                control={control}
                disabled={disabled}
              />
            ) : null}
            <OneField
              spec={item}
              path={`${path}.items.${i}.v`}
              control={control}
              disabled={disabled}
            />
            <div>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={disabled}
                aria-label={`Remove ${name}`}
                onClick={() => {
                  // Focus first: a field that loses focus after its row is gone puts it back.
                  // The list takes it for now, as Add is off while the list is full.
                  box.current?.focus();
                  remove(i);
                  setTimeout(() => add.current?.focus(), 0);
                }}
              >
                <Trash2Icon aria-hidden="true" data-icon="inline-start" />
                Remove
              </Button>
            </div>
          </div>
        );
      })}
      <SelfError path={path} control={control} />
      <div>
        <Button
          ref={add}
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled || (max !== undefined && fields.length >= max)}
          onClick={() =>
            append(
              spec.kind === "map"
                ? { k: "", v: defaultValue(spec.item) }
                : { v: defaultValue(spec.item) },
            )
          }
        >
          <PlusIcon aria-hidden="true" data-icon="inline-start" />
          Add to {spec.label}
        </Button>
      </div>
    </FieldSet>
  );
}

/** Several kinds of value: pick the kind, then fill its field. */
function Union({ spec, path, control, disabled }: Props<Of<"union">>) {
  const id = useId();
  const {
    field: { ref, ...field },
    fieldState,
  } = useController({ name: `${path}.kind`, control });
  const kind = typeof field.value === "string" ? field.value : "";
  const variant = kind === "" ? undefined : spec.variants[Number(kind)];
  const invalid = fieldState.error !== undefined;
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <Field data-invalid={invalid || undefined}>
        <FieldLabel htmlFor={id}>{`Kind of ${labelOf(spec)}`}</FieldLabel>
        <NativeSelect
          id={id}
          ref={ref}
          name={field.name}
          value={kind}
          onChange={(e) => field.onChange(e.target.value)}
          onBlur={field.onBlur}
          disabled={disabled}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? `${id}-error` : undefined}
        >
          {spec.required && kind !== "" ? null : (
            <NativeSelectOption value="">Not set</NativeSelectOption>
          )}
          {spec.variants.map((v, i) => (
            <NativeSelectOption key={v.key} value={String(i)}>
              {v.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <Help>{spec.description}</Help>
        {fieldState.error?.message ? (
          <FieldMessage id={`${id}-error`}>{fieldState.error.message}</FieldMessage>
        ) : null}
      </Field>
      {variant ? (
        <OneField
          key={variant.key}
          spec={{ ...variant, label: spec.label }}
          path={`${path}.${variant.key}`}
          control={control}
          disabled={disabled}
        />
      ) : null}
    </div>
  );
}

function OneField({ mentioned, ...props }: Props) {
  const id = useId();
  const value = useWatch({ control: props.control, name: props.path }) as FormValue | undefined;
  const { spec } = props;
  // A single control says it itself; a group, a list or a typed value is wrapped.
  const own =
    rawOf(value) === null &&
    !["group", "list", "map", "union", "json", "const"].includes(spec.kind);
  if (own) return <Drawn {...props} value={value} mentioned={mentioned} />;
  // Wrapped whether mentioned or not, so a mark does not draw the fields inside anew.
  return (
    <div
      role={mentioned ? "group" : undefined}
      tabIndex={mentioned ? -1 : undefined}
      data-mentioned={mentioned || undefined}
      aria-labelledby={mentioned ? id : undefined}
      className="flex min-w-0 flex-col gap-2"
    >
      {mentioned ? <Mention id={id} /> : null}
      <Drawn {...props} value={value} />
    </div>
  );
}

function Drawn({
  spec,
  path,
  control,
  disabled,
  value,
  mentioned,
}: Props & { value: FormValue | undefined }) {
  const props = { path, control, disabled };
  if (spec.kind === "json") return <JsonInput spec={spec} reason={spec.reason} {...props} />;
  if (rawOf(value) !== null) {
    return (
      <JsonInput
        spec={spec}
        reason="the saved value does not fit the form"
        {...props}
        path={`${path}.raw`}
      />
    );
  }
  switch (spec.kind) {
    case "group":
      return <Group spec={spec} {...props} />;
    case "list":
    case "map":
      return <Repeated spec={spec} {...props} />;
    case "union":
      return <Union spec={spec} {...props} />;
    case "const":
      return (
        <p className="text-meta text-foreground-secondary">
          {spec.label}: <span className="font-mono break-all">{JSON.stringify(spec.value)}</span>
        </p>
      );
    default:
      return <Leaf spec={spec} mentioned={mentioned} {...props} />;
  }
}

/** Required fields first; many optional ones are folded away until asked for, or in error. */
function Fields({
  fields,
  prefix,
  control,
  disabled,
  mentioned,
}: {
  fields: FieldSpec[];
  prefix: string;
  control: AnyControl;
  disabled?: boolean;
  mentioned?: ReadonlySet<string>;
}) {
  const id = useId();
  const [opened, setOpened] = useState(false);
  const [seen, setSeen] = useState<ReadonlySet<string>>();
  const { errors } = useFormState({ control });
  const required = fields.filter((f) => f.required);
  // Fields the server says one of which is needed are never folded away.
  const groups = [
    ...new Set(fields.map((f) => f.oneOf).filter((group) => group !== undefined)),
  ].map((group) => fields.filter((f) => f.oneOf === group));
  const optional = fields.filter((f) => !f.required && f.oneOf === undefined);
  if (mentioned !== seen) {
    setSeen(mentioned);
    if (optional.some((f) => mentioned?.has(f.name))) setOpened(true);
  }
  const folded = optional.length > OPTIONAL_SHOWN;
  const open = opened || optional.some((f) => get(errors, `${prefix}.${f.key}`) !== undefined);
  const draw = (spec: FieldSpec) => (
    <OneField
      key={spec.key}
      spec={spec}
      path={`${prefix}.${spec.key}`}
      control={control}
      disabled={disabled}
      mentioned={mentioned?.has(spec.name)}
    />
  );
  return (
    <>
      {required.map(draw)}
      {groups.map((group) => (
        <FieldSet key={group[0]!.key} className={BOX}>
          <FieldLegend variant="label" className="px-1">
            At least one of these is needed
          </FieldLegend>
          <FieldDescription>
            Read from the server&apos;s description. The server decides.
          </FieldDescription>
          {group.map(draw)}
        </FieldSet>
      ))}
      {folded ? (
        <>
          <div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-expanded={open}
              aria-controls={id}
              onClick={() => setOpened(!open)}
            >
              <ChevronRightIcon
                aria-hidden="true"
                data-icon="inline-start"
                className={open ? "rotate-90" : undefined}
              />
              Optional fields ({optional.length})
            </Button>
          </div>
          <div id={id} hidden={!open} className={open ? "flex min-w-0 flex-col gap-4" : undefined}>
            {optional.map(draw)}
          </div>
        </>
      ) : (
        optional.map(draw)
      )}
    </>
  );
}

/** The inputs of a parsed schema (`parseSchema`), with the values under `prefix` of the form. */
export function SchemaFields<T extends FieldValues>({
  fields,
  control,
  prefix,
  disabled,
  mentioned,
}: {
  fields: FieldSpec[];
  control: Control<T>;
  prefix: string;
  disabled?: boolean;
  /** Names of the fields a server's error speaks of. */
  mentioned?: ReadonlySet<string>;
}) {
  return (
    <Fields
      fields={fields}
      prefix={prefix}
      control={control as unknown as AnyControl}
      disabled={disabled}
      mentioned={mentioned}
    />
  );
}

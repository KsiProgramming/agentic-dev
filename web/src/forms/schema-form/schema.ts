/**
 * A form drawn from a JSON Schema (15.8): a tool's arguments, and the options of a template.
 *
 * The schema is data from another system. One value the form cannot draw becomes a JSON field
 * with the reason; only a root that is not an object refuses the whole form.
 *
 * Form values are keyed by each field's position (`f0`, `f1`), never by its name: a server may
 * name a property `a.b`, `items[0]` or `__proto__`, and a form library reads those as paths.
 * `toZod` checks the values and `toParameters` turns them into the arguments object; `valuesFrom`
 * is its inverse, for arguments already saved. An empty optional field is left out.
 *
 * Two modes: a template's options (the default: text is trimmed and every yes/no and list of
 * choices is sent, as before 15.8) and a tool's arguments (`tool: true`).
 */
import { z } from "zod";

interface Common {
  /** The property's name in the arguments. */
  name: string;
  /** Where its value lives in the form. */
  key: string;
  label: string;
  description?: string;
  required: boolean;
  /** The schema also allows `null`: a required field left empty sends it. */
  nullable?: boolean;
  example?: string;
  /** Why the field starts filled in, when the schema did not say so. */
  note?: string;
  /** A tool's argument, not a template's option. */
  tool?: boolean;
  /** The server says at least one of the fields of this group is needed: the group's number. A
   * hint read from its text, so nothing is checked. */
  oneOf?: number;
}

export type FieldSpec = Common &
  (
    | {
        kind: "string";
        default?: string;
        minLength?: number;
        maxLength?: number;
        pattern?: string;
        format?: string;
        /** Long text: a textarea. */
        multiline: boolean;
      }
    | {
        kind: "string-list";
        default?: string[];
        /** Values the server gives as examples. Never the only ones allowed. */
        suggestions?: string[];
        minItems?: number;
        maxItems?: number;
        itemMinLength?: number;
        itemMaxLength?: number;
      }
    /** `options` are what is shown and kept in the form, `values` what is sent. */
    | { kind: "enum"; default?: string; options: string[]; values: unknown[] }
    /** A list of choices (`array` of `enum`): one checkbox per option. */
    | {
        kind: "enum-list";
        default?: string[];
        options: string[];
        values: unknown[];
        minItems?: number;
        maxItems?: number;
      }
    /** `integer` takes whole numbers only, `number` any finite one. */
    | ({ kind: "integer" | "number"; default?: number } & Range)
    /** One number per line. */
    | ({
        kind: "number-list";
        integer: boolean;
        default?: number[];
        minItems?: number;
        maxItems?: number;
      } & Range)
    /** A tool's optional yes/no with no default also has "Not set" (`unsettable`). */
    | { kind: "boolean"; default?: boolean; unsettable?: boolean }
    | { kind: "const"; default?: unknown; value: unknown }
    | { kind: "group"; default?: unknown; fields: FieldSpec[] }
    | { kind: "list"; default?: unknown; item: FieldSpec; minItems?: number; maxItems?: number }
    | { kind: "map"; default?: unknown; item: FieldSpec }
    | { kind: "union"; default?: unknown; variants: FieldSpec[] }
    | { kind: "json"; default?: unknown; reason: string }
  );

interface Range {
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
}

/** A field's value: text, a yes/no, or an object of more values. Not spelled out as a recursive
 * type, which the form library cannot follow. */
export type FormValue = unknown;
export type FormValues = Record<string, FormValue>;
export type Parameters = Record<string, unknown>;

/** Above this many characters a string option is edited in a textarea. */
const MULTILINE_FROM = 200;
/** A schema past these is drawn as JSON from there on. */
export const MAX_DEPTH = 6;
export const MAX_FIELDS = 200;
/** A required list starts with its least number of items, up to this many. */
const MAX_STARTING_ITEMS = 10;

type Json = Record<string, unknown>;

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `object[name]` only when it is the object's own property: `constructor` is not one. */
function own(object: Json, name: string): unknown {
  return Object.getOwnPropertyDescriptor(object, name)?.value;
}

function num(value: unknown): number | undefined {
  return typeof value === "number" ? value : undefined;
}

function str(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

/** "Extra Instructions" (Pydantic's title) → "Extra instructions". */
export function sentenceCase(title: string): string {
  const lower = title.toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

function words(name: string): string {
  return name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ");
}

function equal(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (Array.isArray(a)) {
    return Array.isArray(b) && a.length === b.length && a.every((x, i) => equal(x, b[i]));
  }
  if (!isObject(a) || !isObject(b)) return false;
  const keys = Object.keys(a);
  return (
    keys.length === Object.keys(b).length &&
    keys.every((k) => Object.hasOwn(b, k) && equal(own(a, k), own(b, k)))
  );
}

// ---------------------------------------------------------------------------------------- parse

interface Context {
  root: Json;
  tool: boolean;
  english: boolean;
  fields: number;
  /** References and `allOf` parts followed: a few lines of schema can ask for millions. */
  followed: number;
}

const MAX_FOLLOWED = 5000;

/** What `#/a/b` points to in the schema. */
function pointed(root: Json, pointer: string): unknown {
  let at: unknown = root;
  for (const part of pointer.slice(2).split("/")) {
    const name = part.replaceAll("~1", "/").replaceAll("~0", "~");
    at = isObject(at) ? own(at, name) : undefined;
  }
  return at;
}

/** `schema` with its local `$ref` and simple `allOf` put in place, or why it cannot be. */
function resolve(
  context: Context,
  schema: Json,
  seen: ReadonlySet<string>,
): { schema: Json; seen: ReadonlySet<string> } | string {
  const { $ref: ref, allOf, ...rest } = schema;
  context.followed += 1;
  if (context.followed > MAX_FOLLOWED) return "it combines too many schemas";
  if (typeof ref === "string") {
    if (!ref.startsWith("#/")) return "it refers to another document";
    if (seen.has(ref)) return "it refers to itself";
    const target = pointed(context.root, ref);
    if (!isObject(target)) return "it refers to nothing";
    return resolve(
      context,
      { ...target, ...rest, ...(allOf ? { allOf } : {}) },
      new Set([...seen, ref]),
    );
  }
  if (!Array.isArray(allOf)) return { schema, seen };
  let merged: Json = rest;
  let all = seen;
  for (const part of allOf) {
    if (!isObject(part)) return "it combines schemas the form cannot merge";
    const inner = resolve(context, part, seen);
    if (typeof inner === "string") return inner;
    all = new Set([...all, ...inner.seen]);
    const next = inner.schema;
    if (merged.type !== undefined && next.type !== undefined && !equal(merged.type, next.type)) {
      return "it combines different types";
    }
    const properties = { ...(merged.properties as Json), ...(next.properties as Json) };
    const required = [
      ...(Array.isArray(merged.required) ? merged.required : []),
      ...(Array.isArray(next.required) ? next.required : []),
    ];
    merged = {
      ...merged,
      ...next,
      ...(Object.keys(properties).length > 0 ? { properties } : {}),
      ...(required.length > 0 ? { required: [...new Set(required)] } : {}),
    };
  }
  return { schema: merged, seen: all };
}

const TYPE_NAMES: Record<string, string> = {
  string: "Text",
  number: "Number",
  integer: "Whole number",
  boolean: "Yes or no",
  array: "List",
  object: "Group",
};

const MAX_SUGGESTIONS = 20;
const MAX_SUGGESTION = 64;
/** How much of a server's text is searched for examples or a rule: it can be any length. */
const SEARCHED = 6000;
const QUOTED = /^(?:"([^"\\]*)"|'([^'\\]*)')$/;

const usable = (value: unknown): value is string =>
  typeof value === "string" &&
  value.trim() === value &&
  value !== "" &&
  value.length <= MAX_SUGGESTION &&
  !value.includes("\n");

/** The first `["a", "b"]` written in the text, of two quoted words or more. */
function quotedList(text: string): string[] {
  for (const [, inside = ""] of text.slice(0, SEARCHED).matchAll(/\[([^[\]]{1,1500})\]/g)) {
    const parts = inside
      .split(",")
      .map((part) => part.trim())
      .filter((part) => !["", "...", "\u2026", "etc."].includes(part));
    const values = parts.map((part) => {
      const found = QUOTED.exec(part);
      return found?.[1] ?? found?.[2];
    });
    if (values.length >= 2 && values.every(usable)) return values;
  }
  return [];
}

/** What a list of texts can be filled with: the schema's `examples`, else a list its
 * description writes out. */
function suggestionsOf(property: Json, items: Json): string[] | undefined {
  const given = [property.examples, items.examples]
    .flatMap((examples) => (Array.isArray(examples) ? examples.slice(0, MAX_SUGGESTIONS) : []))
    .flat()
    .filter(usable);
  const found = given.length
    ? given
    : [property.description, items.description]
        .map((text) => quotedList(str(text) ?? ""))
        .find((list) => list.length > 0);
  return found ? [...new Set(found)].slice(0, MAX_SUGGESTIONS) : undefined;
}

/** Whether `text` holds `name` as a word of its own, not as a part of a longer name or path. */
function namedIn(text: string, name: string): boolean {
  for (let at = text.indexOf(name); at >= 0; at = text.indexOf(name, at + 1)) {
    const before = text.slice(Math.max(0, at - 1), at);
    const after = text.slice(at + name.length, at + name.length + 2);
    if (!/[\w./-]/.test(before) && !/^(?:[\w/-]|\.\w)/.test(after)) return true;
  }
  return false;
}

/** One name of a written list, perhaps quoted or followed by a remark in brackets. */
const LISTED = /\s*(?:the\s+)?[`'"]?([\w-]+)[`'"]?(?:\s*\([^()]*\))?/y;
const SEPARATOR = /\s*(?:,\s*(?:(?:and\/or|or|and)\s)?|\/|(?:and\/or|or|and)\s)/y;

/** The names at the start of `text`, written as a list: "a, b or c with a value" gives a, b, c. */
function listedNames(text: string): string[] {
  const names: string[] = [];
  let at = 0;
  for (;;) {
    LISTED.lastIndex = at;
    const name = LISTED.exec(text)?.[1];
    if (name === undefined) return names;
    names.push(name);
    SEPARATOR.lastIndex = LISTED.lastIndex;
    if (!SEPARATOR.test(text)) return names;
    at = SEPARATOR.lastIndex;
  }
}

/** The groups of fields of which the server says one at least is needed: `anyOf` of `required`
 * in the schema, or "at least one of a, b or c" in its text. */
function needed(fields: FieldSpec[], root: Json, texts: string[]): string[][] {
  const groups: string[][] = [];
  const several = root.anyOf ?? root.oneOf;
  // Only one name each: `[["a", "b"], ["c"]]` is not "at least one of a, b, c".
  const single = (s: unknown) =>
    isObject(s) && Array.isArray(s.required) && s.required.length === 1;
  if (Array.isArray(several) && several.every(single)) {
    groups.push(several.flatMap((s) => (s as Json).required as string[]));
  }
  for (const text of texts) {
    for (const [, list = ""] of text
      .slice(0, SEARCHED)
      .matchAll(/at least one of\s+([^.;\n]{1,300})/gi)) {
      groups.push(listedNames(list));
    }
  }
  return groups;
}

function markNeeded(fields: FieldSpec[], root: Json, about: string): FieldSpec[] {
  const texts = [about, ...fields.map((f) => f.description ?? "")];
  const group = new Map<string, number>();
  for (const [i, names] of needed(fields, root, texts).entries()) {
    const found = fields.filter((f) => names.includes(f.name));
    if (found.length < 2 || found.some((f) => f.required || group.has(f.name))) continue;
    for (const f of found) group.set(f.name, i);
  }
  return fields.map((f) => (group.has(f.name) ? { ...f, oneOf: group.get(f.name) } : f));
}

/** A name no sentence holds by chance: `daily_variables`, `maxResults`, `admin1`. */
const DISTINCT = /[_\d-]|[a-z][A-Z]/;

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * The fields a server's error message speaks of. A distinct name counts as a word of its own.
 * A plain word ("name", "query") counts only when written as a name: in quotes, beside
 * "parameter", "field" or "argument", or alone at the start of a line.
 */
export function mentionedFields(fields: FieldSpec[], message: string): string[] {
  const text = message.slice(0, SEARCHED);
  return fields
    .map((f) => f.name)
    .filter((name) => {
      if (name === "" || name.length > 100) return false;
      if (DISTINCT.test(name)) return namedIn(text, name);
      const word = escaped(name);
      const role = "(?:parameter|field|argument|property)";
      return new RegExp(
        `["'\`]${word}["'\`]|\\b${role}s? ${word}\\b|\\b${word} ${role}\\b|^\\s*${word}\\s*(?::|$)`,
        "im",
      ).test(text);
    });
}

/** An argument that chooses the language of the answer starts in English. */
function englishDefault(
  name: string,
  description: string,
  choices: unknown[] | null,
): string | undefined {
  const last =
    words(name)
      .trim()
      .split(/[\s.]+/)
      .at(-1)
      ?.toLowerCase() ?? "";
  if (!["lang", "language", "locale"].includes(last)) return undefined;
  if (choices) {
    const texts = choices.filter((c): c is string => typeof c === "string");
    return texts.find((c) => c === "en") ?? texts.find((c) => /^en[-_]/i.test(c));
  }
  if (/programming|filter|restrict/i.test(description)) return undefined;
  const codes = /ISO[\s-]*639|BCP[\s-]*47|language codes?|['"`](en|de|fr|es)(-[A-Z]{2})?['"`]/;
  return last !== "language" || codes.test(description) ? "en" : undefined;
}

/** The note of a field the console filled in English. */
export const ENGLISH_NOTE = "Set to English by the console.";

/** Whether an argument of a prompt starts in English (prompts have no schema). */
export function promptDefault(name: string, description: string): string | undefined {
  return englishDefault(name, description, null);
}

function parseField(
  context: Context,
  raw: unknown,
  at: { name: string; key: string; required: boolean; depth: number; seen: ReadonlySet<string> },
): FieldSpec {
  const { name, key, depth } = at;
  let property: Json = isObject(raw) ? raw : {};
  const common = (): Common => {
    const examples = property.examples;
    const first = Array.isArray(examples) ? examples[0] : undefined;
    const title = str(property.title);
    return {
      name,
      key,
      label: sentenceCase(title ?? words(name)),
      description: str(property.description),
      required: at.required,
      example: ["string", "number", "boolean"].includes(typeof first) ? String(first) : undefined,
      ...(context.tool ? { tool: true } : {}),
    };
  };
  const json = (reason: string): FieldSpec => ({
    ...common(),
    kind: "json",
    reason,
    // A default of `null` is the server's own "not given": nothing to fill in or send.
    default: property.default ?? undefined,
  });

  if (!isObject(raw)) return json("it has no schema");
  context.fields += 1;
  if (context.fields > MAX_FIELDS) return json(`the form stops at ${MAX_FIELDS} fields`);
  if (depth > MAX_DEPTH) return json(`the form stops at ${MAX_DEPTH} levels`);
  const resolved = resolve(context, property, at.seen);
  if (typeof resolved === "string") return json(resolved);
  property = resolved.schema;
  const seen = resolved.seen;
  if ("not" in property || "if" in property) return json("it depends on a condition");

  // Several kinds of value, `null` among them or not.
  const several = property.anyOf ?? property.oneOf;
  let options: unknown[] | null = Array.isArray(several) ? several : null;
  if (!options && Array.isArray(property.type)) {
    options = property.type.map((type) => ({ type }));
  }
  let nullable = false;
  if (options) {
    const outer = { ...property };
    delete outer.anyOf;
    delete outer.oneOf;
    if (Array.isArray(outer.type)) delete outer.type;
    const kinds: Json[] = [];
    for (const option of options) {
      if (!isObject(option)) return json("it accepts several kinds of value");
      const inner = resolve(context, option, seen);
      if (typeof inner === "string") return json(inner);
      if (inner.schema.type === "null") nullable = true;
      else kinds.push(inner.schema);
    }
    if (kinds.length === 0) return json("it only accepts nothing");
    if (kinds.length === 1) {
      property = { ...outer, ...kinds[0] };
      // "X or null" is an optional X; a title of the whole wins over the kind's.
      if (outer.title !== undefined) property.title = outer.title;
    } else if (kinds.every((k) => "const" in k)) {
      property = { ...outer, enum: kinds.map((k) => k.const) };
    } else {
      property = outer;
      const labels = new Set<string>();
      const variants = kinds.map((kind, i) => {
        const type = str(kind.type) ?? (kind.properties ? "object" : "");
        let label = str(kind.title) ?? TYPE_NAMES[type] ?? "Value";
        if (labels.has(label)) label = `${label} ${i + 1}`;
        labels.add(label);
        const variant = parseField(context, kind, {
          name,
          key: `v${i}`,
          required: true,
          depth,
          seen,
        });
        return { ...variant, label };
      });
      return {
        ...common(),
        kind: "union",
        variants,
        required: at.required && !nullable,
        default: property.default ?? undefined,
      };
    }
  }

  const base: Common = { ...common(), ...(nullable ? { nullable: true } : {}) };
  const fallback = property.default ?? undefined;

  if ("const" in property) {
    return { ...base, kind: "const", value: property.const, default: fallback };
  }
  if (Array.isArray(property.enum)) {
    const values = property.enum.filter((v) => v !== null);
    if (values.length < property.enum.length) base.nullable = true;
    const labels = choiceLabels(values);
    if (labels === null || values.length === 0) return json("its choices cannot be listed");
    const english = context.english
      ? englishDefault(name, `${str(property.title) ?? ""} ${base.description ?? ""}`, values)
      : undefined;
    const chosen = english ?? fallback;
    const index = values.findIndex((v) => equal(v, chosen));
    return {
      ...base,
      kind: "enum",
      options: labels,
      values,
      default: index >= 0 ? labels[index] : undefined,
      ...(english !== undefined ? { note: ENGLISH_NOTE } : {}),
    };
  }

  const type =
    str(property.type) ??
    (property.properties ? "object" : property.items !== undefined ? "array" : undefined);
  switch (type) {
    case "string": {
      const maxLength = num(property.maxLength);
      const format = str(property.format);
      const english =
        context.english && !format
          ? englishDefault(name, `${str(property.title) ?? ""} ${base.description ?? ""}`, null)
          : undefined;
      return {
        ...base,
        kind: "string",
        default: english ?? str(fallback),
        ...(english !== undefined ? { note: ENGLISH_NOTE } : {}),
        minLength: num(property.minLength),
        maxLength,
        pattern: str(property.pattern),
        format,
        multiline: format === undefined && (maxLength === undefined || maxLength > MULTILINE_FROM),
      };
    }
    case "boolean":
      return {
        ...base,
        kind: "boolean",
        default: typeof fallback === "boolean" ? fallback : undefined,
        ...(context.tool && !at.required && typeof fallback !== "boolean"
          ? { unsettable: true }
          : {}),
      };
    case "integer":
    case "number":
      return { ...base, kind: type, default: num(fallback), ...range(property) };
    case "array": {
      const items = property.items;
      const minItems = num(property.minItems);
      const maxItems = num(property.maxItems);
      if (!isObject(items)) return json("its items have no one schema");
      const inner = resolve(context, items, seen);
      if (typeof inner === "string") return json(inner);
      const item = inner.schema;
      const plain = !("anyOf" in item || "oneOf" in item || "const" in item);
      if (plain && Array.isArray(item.enum)) {
        const labels = choiceLabels(item.enum);
        if (labels === null) return json("its choices cannot be listed");
        const values = item.enum;
        const picked = Array.isArray(fallback)
          ? labels.filter((_, i) => fallback.some((v) => equal(v, values[i])))
          : undefined;
        return {
          ...base,
          kind: "enum-list",
          options: labels,
          values,
          default: picked,
          minItems,
          maxItems,
        };
      }
      if (plain && item.type === "string" && item.format === undefined && !item.pattern) {
        return {
          ...base,
          kind: "string-list",
          default: Array.isArray(fallback)
            ? fallback.filter((v) => typeof v === "string")
            : undefined,
          suggestions: suggestionsOf(property, item),
          minItems,
          maxItems,
          itemMinLength: num(item.minLength),
          itemMaxLength: num(item.maxLength),
        };
      }
      if (plain && (item.type === "integer" || item.type === "number")) {
        return {
          ...base,
          kind: "number-list",
          integer: item.type === "integer",
          default: Array.isArray(fallback)
            ? fallback.filter((v) => typeof v === "number")
            : undefined,
          minItems,
          maxItems,
          ...range(item),
        };
      }
      return {
        ...base,
        kind: "list",
        item: parseField(context, items, {
          name,
          key: "v",
          required: true,
          depth: depth + 1,
          seen,
        }),
        default: fallback,
        minItems,
        maxItems,
      };
    }
    case "object": {
      const properties = isObject(property.properties) ? property.properties : {};
      if (Object.keys(properties).length > 0) {
        if (depth >= MAX_DEPTH) return json(`the form stops at ${MAX_DEPTH} levels`);
        return {
          ...base,
          kind: "group",
          fields: parseProperties(context, property, depth + 1, seen),
          default: fallback,
        };
      }
      const extra = property.additionalProperties;
      if (isObject(extra) && Object.keys(extra).length > 0) {
        const item = parseField(context, extra, {
          name,
          key: "v",
          required: true,
          depth: depth + 1,
          seen,
        });
        return { ...base, kind: "map", item, default: fallback };
      }
      return json("it takes any names and values");
    }
    default:
      return json(type === undefined ? "it has no type" : `its type is ${type}`);
  }
}

function range(property: Json): Range {
  return {
    minimum: num(property.minimum),
    maximum: num(property.maximum),
    ...(typeof property.exclusiveMinimum === "number"
      ? { exclusiveMinimum: property.exclusiveMinimum }
      : {}),
    ...(typeof property.exclusiveMaximum === "number"
      ? { exclusiveMaximum: property.exclusiveMaximum }
      : {}),
  };
}

/** What each choice is called: the text itself, or JSON when the choices are not all text. */
function choiceLabels(values: unknown[]): string[] | null {
  const scalar = values.every((v) => ["string", "number", "boolean"].includes(typeof v));
  if (!scalar) return null;
  const text = values.every((v) => typeof v === "string");
  const labels = values.map((v) => (text ? (v as string) : JSON.stringify(v)));
  return new Set(labels).size === labels.length && !labels.includes("") ? labels : null;
}

function parseProperties(
  context: Context,
  schema: Json,
  depth: number,
  seen: ReadonlySet<string>,
): FieldSpec[] {
  const properties = isObject(schema.properties) ? schema.properties : {};
  const required = new Set(Array.isArray(schema.required) ? schema.required : []);
  return Object.entries(properties).map(([name, raw], i) =>
    parseField(context, raw, { name, key: `f${i}`, required: required.has(name), depth, seen }),
  );
}

/** The fields of an arguments schema, in its order, or why no form can be drawn at all. */
export function parseSchema(
  schema: unknown,
  {
    tool = false,
    english = false,
    about = "",
  }: { tool?: boolean; english?: boolean; about?: string } = {},
): { fields: FieldSpec[] } | { error: string } {
  if (!isObject(schema)) return { error: "the schema is not an object" };
  const context: Context = { root: schema, tool, english, fields: 0, followed: 0 };
  const resolved = resolve(context, schema, new Set());
  if (typeof resolved === "string") return { error: resolved };
  const root = resolved.schema;
  if (root.type !== "object" && !isObject(root.properties)) {
    return { error: "the arguments are not an object" };
  }
  if (!root.properties && isObject(root.additionalProperties)) {
    return { error: "it takes any names and values" };
  }
  return { fields: markNeeded(parseProperties(context, root, 1, resolved.seen), root, about) };
}

// --------------------------------------------------------------------------------------- values

/** The non-empty lines of a list field, trimmed. */
export function listItems(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

const text = (value: FormValue | undefined): string => (typeof value === "string" ? value : "");

const record = (value: FormValue | undefined): FormValues =>
  isObject(value) ? (value as FormValues) : {};

const items = (value: FormValue | undefined): FormValues[] => {
  const list = record(value).items;
  return Array.isArray(list) ? list.map(record) : [];
};

/** The JSON a field is edited as when it holds what the form cannot (`{raw}`). */
export function rawOf(value: FormValue | undefined): string | null {
  const raw = isObject(value) ? (value as FormValues).raw : undefined;
  return typeof raw === "string" ? raw : null;
}

/** A field's value when nothing has been entered. */
export function emptyValue(f: FieldSpec): FormValue {
  switch (f.kind) {
    case "boolean":
      return f.unsettable ? "" : false;
    case "group":
      return { on: f.required, ...defaultValues(f.fields) };
    case "list": {
      const start = f.required ? Math.min(f.minItems ?? 1, MAX_STARTING_ITEMS) : 0;
      return { items: Array.from({ length: start }, () => ({ v: defaultValue(f.item) })) };
    }
    case "map":
      return { items: [] };
    case "union":
      return {
        kind: f.required ? "0" : "",
        ...Object.fromEntries(f.variants.map((v) => [v.key, defaultValue(v)])),
      };
    default:
      return "";
  }
}

/** A field's starting value: its default, or empty. */
export function defaultValue(f: FieldSpec): FormValue {
  if (f.default === undefined) return emptyValue(f);
  switch (f.kind) {
    case "string":
      return f.format === "date-time" ? localDateTime(f.default) : f.default;
    case "enum":
      return f.default;
    case "string-list":
    case "enum-list":
    case "number-list":
      return f.default.join("\n");
    case "integer":
    case "number":
      return String(f.default);
    case "boolean":
      return f.default;
    default:
      return valueFrom(f, f.default);
  }
}

export function defaultValues(fields: FieldSpec[]): FormValues {
  return Object.fromEntries(fields.map((f) => [f.key, defaultValue(f)]));
}

const OMIT = Symbol("left out");

/** `2026-03-01T10:30` as typed in the browser, with that moment's offset from UTC. */
export function withOffset(local: string): string {
  const moment = new Date(local);
  if (Number.isNaN(moment.getTime())) return local;
  const minutes = -moment.getTimezoneOffset();
  const two = (n: number) => String(Math.floor(Math.abs(n))).padStart(2, "0");
  const seconds = local.length === 16 ? ":00" : "";
  return `${local}${seconds}${minutes < 0 ? "-" : "+"}${two(minutes / 60)}:${two(minutes % 60)}`;
}

/** A date and time with an offset, as the browser's `datetime-local` shows it. */
function localDateTime(value: string): string {
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) return value;
  const two = (n: number) => String(n).padStart(2, "0");
  const date = `${moment.getFullYear()}-${two(moment.getMonth() + 1)}-${two(moment.getDate())}`;
  const seconds = moment.getSeconds() === 0 ? "" : `:${two(moment.getSeconds())}`;
  return `${date}T${two(moment.getHours())}:${two(moment.getMinutes())}${seconds}`;
}

/** What a field sends, or `OMIT`. */
function serialize(f: FieldSpec, value: FormValue | undefined): unknown {
  const raw = f.kind === "json" && typeof value === "string" ? value : rawOf(value);
  if (raw !== null) {
    if (raw.trim() === "") return OMIT;
    try {
      return JSON.parse(raw) as unknown;
    } catch {
      return OMIT;
    }
  }
  const empty = f.required && f.nullable ? null : OMIT;
  switch (f.kind) {
    case "string": {
      const typed = text(value);
      if (typed.trim() === "") return empty;
      // A template's option is trimmed; a tool's argument goes as typed.
      if (f.format === "date-time") return withOffset(typed.trim());
      if (f.format === "time") return /^\d\d:\d\d$/.test(typed) ? `${typed}:00` : typed;
      return f.tool ? typed : typed.trim();
    }
    case "enum": {
      const index = f.options.indexOf(text(value));
      return index < 0 ? empty : f.values[index];
    }
    case "boolean":
      if (!f.unsettable) return value === true;
      return value === "true" ? true : value === "false" ? false : empty;
    case "integer":
    case "number": {
      const typed = text(value).trim();
      return typed === "" ? empty : Number(typed);
    }
    case "string-list": {
      const lines = listItems(text(value));
      return lines.length > 0 ? lines : empty;
    }
    case "number-list": {
      const lines = listItems(text(value));
      return lines.length > 0 ? lines.map(Number) : empty;
    }
    case "enum-list": {
      // Every option offered, in its order: for a template, unchecking them all is a choice too.
      const picked = new Set(listItems(text(value)));
      const chosen = f.values.filter((_, i) => picked.has(f.options[i]!));
      return chosen.length > 0 || !f.tool || f.required || f.default !== undefined ? chosen : empty;
    }
    case "const":
      return f.required || f.default !== undefined ? f.value : OMIT;
    case "group": {
      if (!f.required && record(value).on !== true) return empty;
      return toParameters(f.fields, record(value));
    }
    case "list": {
      const list = items(value);
      if (list.length === 0 && !f.required && f.default === undefined) return empty;
      return list.map((entry) => serialize(f.item, entry.v)).filter((v) => v !== OMIT);
    }
    case "map": {
      const list = items(value);
      if (list.length === 0 && !f.required && f.default === undefined) return empty;
      // `fromEntries` defines each name as a property of the object, `__proto__` included.
      return Object.fromEntries(
        list
          .map((entry) => [text(entry.k), serialize(f.item, entry.v)] as const)
          .filter(([name, v]) => name !== "" && v !== OMIT),
      );
    }
    case "union": {
      const variant = f.variants[Number(text(record(value).kind) || NaN)];
      return variant ? serialize(variant, record(value)[variant.key]) : empty;
    }
    case "json":
      return OMIT;
  }
}

/** The arguments for valid form values. Empty optional fields are left out. */
export function toParameters(fields: FieldSpec[], values: FormValues): Parameters {
  const entries: [string, unknown][] = [];
  for (const f of fields) {
    const value = serialize(f, values[f.key]);
    if (value !== OMIT) entries.push([f.name, value]);
  }
  // Saved arguments the schema does not name are kept as they were.
  const extra = typeof values.extra === "string" ? (JSON.parse(values.extra) as Json) : {};
  return Object.fromEntries([...entries, ...Object.entries(extra)]);
}

/** Whether `sent` is `saved`, perhaps with a default filled in for what `saved` left out. */
function keeps(sent: unknown, saved: unknown): boolean {
  if (Array.isArray(saved)) {
    return (
      Array.isArray(sent) &&
      sent.length === saved.length &&
      saved.every((v, i) => keeps(sent[i], v))
    );
  }
  if (!isObject(saved)) return equal(sent, saved);
  return (
    isObject(sent) &&
    Object.keys(saved).every((k) => Object.hasOwn(sent, k) && keeps(own(sent, k), own(saved, k)))
  );
}

/** The form's value for `value`, or `undefined` when the field cannot hold it. */
function fill(f: FieldSpec, value: unknown): FormValue | undefined {
  switch (f.kind) {
    case "string":
      if (typeof value !== "string") return undefined;
      if (f.format === "date-time") return localDateTime(value);
      if (f.format === "time") return value.replace(/^(\d\d:\d\d):00$/, "$1");
      return value;
    case "enum": {
      const index = f.values.findIndex((v) => equal(v, value));
      return index < 0 ? undefined : f.options[index];
    }
    case "boolean":
      if (typeof value !== "boolean") return undefined;
      return f.unsettable ? String(value) : value;
    case "integer":
    case "number":
      return typeof value === "number" ? String(value) : undefined;
    case "string-list":
    case "number-list":
      return Array.isArray(value) ? value.map(String).join("\n") : undefined;
    case "enum-list":
      if (!Array.isArray(value)) return undefined;
      return f.options.filter((_, i) => value.some((v) => equal(v, f.values[i]))).join("\n");
    case "const":
      return "";
    case "group":
      // A name the group has no field for would be kept out of sight: the whole is JSON then.
      return isObject(value) && Object.keys(value).every((k) => keyOf(f.fields, k) !== undefined)
        ? { on: true, ...valuesFrom(f.fields, value) }
        : undefined;
    case "list":
      return Array.isArray(value)
        ? { items: value.map((v) => ({ v: valueFrom(f.item, v) })) }
        : undefined;
    case "map":
      return isObject(value)
        ? {
            items: Object.entries(value).map(([k, v]) => ({ k, v: valueFrom(f.item, v) })),
          }
        : undefined;
    case "union": {
      for (const [i, variant] of f.variants.entries()) {
        const filled = fill(variant, value);
        if (filled !== undefined && keeps(serialize(variant, filled), value)) {
          return { ...record(emptyValue(f)), kind: String(i), [variant.key]: filled };
        }
      }
      return undefined;
    }
    case "json":
      return JSON.stringify(value, null, 2);
  }
}

/** The form's value for a saved one. What the field cannot hold exactly is kept as JSON. */
export function valueFrom(f: FieldSpec, value: unknown): FormValue {
  const filled = fill(f, value);
  if (filled !== undefined && keeps(serialize(f, filled), value)) return filled;
  return f.kind === "json"
    ? JSON.stringify(value, null, 2)
    : { raw: JSON.stringify(value, null, 2) };
}

/** The form's values for saved arguments: the inverse of `toParameters`. */
export function valuesFrom(fields: FieldSpec[], args: Json): FormValues {
  const values = defaultValues(fields);
  for (const f of fields) {
    if (Object.hasOwn(args, f.name)) values[f.key] = valueFrom(f, own(args, f.name));
  }
  const known = new Set(fields.map((f) => f.name));
  const extra = Object.entries(args).filter(([name]) => !known.has(name));
  if (extra.length > 0) values.extra = JSON.stringify(Object.fromEntries(extra));
  return values;
}

// ----------------------------------------------------------------------------------- validation

export interface Issue {
  path: (string | number)[];
  message: string;
}

function patternOf(source: string): RegExp | null {
  try {
    return new RegExp(source);
  } catch {
    // A Python-only construct: the server still checks it.
    return null;
  }
}

const DECIMAL = /^-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;

/** Why `typed` is not a number the schema takes, or null. */
function numberProblem(typed: string, integer: boolean, range: Range): string | null {
  const n = Number(typed);
  if (integer && (!/^-?\d+$/.test(typed) || !Number.isSafeInteger(n))) {
    return "Enter a whole number.";
  }
  if (!integer && (!DECIMAL.test(typed) || !Number.isFinite(n))) return "Enter a number.";
  if (range.minimum !== undefined && n < range.minimum) return `Use ${range.minimum} or more.`;
  if (range.maximum !== undefined && n > range.maximum) return `Use ${range.maximum} or less.`;
  if (range.exclusiveMinimum !== undefined && n <= range.exclusiveMinimum) {
    return `Use more than ${range.exclusiveMinimum}.`;
  }
  if (range.exclusiveMaximum !== undefined && n >= range.exclusiveMaximum) {
    return `Use less than ${range.exclusiveMaximum}.`;
  }
  return null;
}

function validate(
  f: FieldSpec,
  value: FormValue | undefined,
  path: (string | number)[],
  issues: Issue[],
): void {
  const add = (message: string, at: (string | number)[] = path) => {
    issues.push({ path: at, message });
  };
  const required = f.required && !f.nullable;
  const needed = () => add(`${f.label} is required.`);

  const raw = f.kind === "json" && typeof value === "string" ? value : rawOf(value);
  if (raw !== null) {
    const at = f.kind === "json" && typeof value === "string" ? path : [...path, "raw"];
    if (raw.trim() === "") {
      if (required) add(`${f.label} is required.`, at);
      return;
    }
    try {
      JSON.parse(raw);
    } catch {
      add("This is not valid JSON.", at);
    }
    return;
  }

  switch (f.kind) {
    case "string": {
      const typed = text(value).trim();
      if (typed === "") {
        if (required) needed();
        return;
      }
      if (f.minLength !== undefined && typed.length < f.minLength) {
        add(`Use at least ${f.minLength} characters.`);
      }
      if (f.maxLength !== undefined && typed.length > f.maxLength) {
        add(`Use at most ${f.maxLength} characters.`);
      }
      const pattern = f.pattern ? patternOf(f.pattern) : null;
      if (f.format === "email" && !/^[^@\s]+@[^@\s]+$/.test(typed)) {
        add("Enter an email address.");
      } else if (f.format === "uri" && !URL.canParse(typed)) {
        add("Enter a full address, starting with a scheme such as https://.");
      } else if (pattern && !["date-time", "time"].includes(f.format ?? "")) {
        if (!pattern.test(typed)) add("This is not in the expected format.");
      }
      return;
    }
    case "enum":
      if (f.options.includes(text(value))) return;
      if (required || text(value) !== "") add("Pick one of the options.");
      return;
    case "integer":
    case "number": {
      const typed = text(value).trim();
      if (typed === "") {
        if (required) needed();
        return;
      }
      const problem = numberProblem(typed, f.kind === "integer", f);
      if (problem) add(problem);
      return;
    }
    case "string-list":
    case "number-list": {
      const lines = listItems(text(value));
      if (lines.length === 0) {
        if (required) needed();
        return;
      }
      if (f.minItems !== undefined && lines.length < f.minItems) {
        add(`Use at least ${f.minItems} lines.`);
      }
      if (f.maxItems !== undefined && lines.length > f.maxItems) {
        add(`Use at most ${f.maxItems} lines.`);
      }
      if (f.kind === "number-list") {
        for (const [i, line] of lines.entries()) {
          const problem = numberProblem(line, f.integer, f);
          if (problem) return add(`Line ${i + 1}: ${problem}`);
        }
        return;
      }
      const max = f.itemMaxLength;
      if (max !== undefined && lines.some((line) => line.length > max)) {
        add(`Each line can have at most ${max} characters.`);
      }
      const min = f.itemMinLength;
      if (min !== undefined && lines.some((line) => line.length < min)) {
        add(`Each line needs at least ${min} characters.`);
      }
      return;
    }
    case "enum-list": {
      const picked = listItems(text(value));
      // An optional list a tool's user left alone is not sent, so it has no least number.
      if (picked.length === 0 && f.tool && !f.required) return;
      const min = f.minItems ?? (required ? 1 : 0);
      if (picked.length < min) add(min === 1 ? "Pick at least one." : `Pick at least ${min}.`);
      if (f.maxItems !== undefined && picked.length > f.maxItems) {
        add(`Pick at most ${f.maxItems}.`);
      }
      return;
    }
    case "group":
      if (!f.required && record(value).on !== true) return;
      for (const child of f.fields) {
        validate(child, record(value)[child.key], [...path, child.key], issues);
      }
      return;
    case "list":
    case "map": {
      const list = items(value);
      if (list.length === 0 && !f.required) return;
      if (f.kind === "list") {
        const min = f.minItems ?? (required ? 1 : 0);
        if (list.length < min) add(`Add at least ${min}.`, [...path, "self"]);
        if (f.maxItems !== undefined && list.length > f.maxItems) {
          add(`Use at most ${f.maxItems}.`, [...path, "self"]);
        }
      }
      const names = new Set<string>();
      for (const [i, entry] of list.entries()) {
        if (f.kind === "map") {
          const name = text(entry.k);
          if (name === "") add("Give it a name.", [...path, "items", i, "k"]);
          else if (names.has(name)) add("This name is used twice.", [...path, "items", i, "k"]);
          names.add(name);
        }
        validate(f.item, entry.v, [...path, "items", i, "v"], issues);
      }
      return;
    }
    case "union": {
      const kind = text(record(value).kind);
      const variant = f.variants[Number(kind || NaN)];
      if (!variant) {
        if (required) add("Pick a kind of value.", [...path, "kind"]);
        return;
      }
      validate(variant, record(value)[variant.key], [...path, variant.key], issues);
      return;
    }
    case "boolean":
      if (f.unsettable && required && value === "") needed();
      return;
    case "const":
    case "json":
      return;
  }
}

/** What is wrong with the form's values, each at the path of its field. */
export function problems(fields: FieldSpec[], values: FormValues): Issue[] {
  const issues: Issue[] = [];
  for (const f of fields) validate(f, values[f.key], [f.key], issues);
  return issues;
}

/** Checks the form's values against the schema's limits (`toParameters` then turns them into
 * the arguments). */
export function toZod(fields: FieldSpec[]) {
  return z.custom<FormValues>().superRefine((values, ctx) => {
    for (const issue of problems(fields, values ?? {})) ctx.addIssue({ code: "custom", ...issue });
  }) as unknown as z.ZodType<FormValues, FormValues>;
}

/** Where the field named `name` keeps its value. */
export function keyOf(fields: FieldSpec[], name: string): string | undefined {
  return fields.find((f) => f.name === name)?.key;
}

/**
 * The template option errors in a refused `POST /runs`: its 422 says
 * `parameters.<name>[.<index>]: <why>`, joined by `; `. Returns them by option name, and the
 * rest of the message (or null).
 */
export function parameterErrors(message: string): {
  byField: Record<string, string>;
  rest: string | null;
} {
  const byField: Record<string, string> = {};
  const rest: string[] = [];
  const text = message.replace(/^Value error, /, "");
  for (const part of text.split("; ")) {
    const match = /^parameters\.([A-Za-z0-9_]+)(?:\.[^:]*)?: (.*)$/.exec(part);
    if (match?.[1] && match[2]) byField[match[1]] ??= match[2];
    else if (part.trim()) rest.push(part.trim());
  }
  return { byField, rest: rest.length > 0 ? rest.join("; ") : null };
}

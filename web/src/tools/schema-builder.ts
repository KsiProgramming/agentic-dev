/**
 * The field builder's model (15.7): a tool's input or output schema as a list of fields, and back.
 *
 * Pure. The server owns what a valid schema is (`schema_problem`, 4.2); this module only writes
 * schemas of a shape that is always valid (an object of scalar fields, closed), and opens a schema
 * as fields only when it can write the same one back. Anything else (`oneOf`, `$ref`, nested
 * objects, bounds, patterns) is `unsupported` and stays in the JSON editor.
 * `schemas/fixtures/tool-schemas.json` is read by a test on each side: the builder opens exactly
 * the cases marked `editable`.
 */

export type FieldType =
  "text" | "integer" | "number" | "boolean" | "choice" | "text_list" | "number_list";

export const FIELD_TYPES: readonly { value: FieldType; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "integer", label: "Whole number" },
  { value: "number", label: "Number" },
  { value: "boolean", label: "Yes / no" },
  { value: "choice", label: "Choice from a list" },
  { value: "text_list", label: "List of text" },
  { value: "number_list", label: "List of numbers" },
];

export interface BuilderField {
  /** A stable key for the row, never written to the schema. */
  key: string;
  name: string;
  type: FieldType;
  description: string;
  required: boolean;
  /** The options of a `choice`; empty for any other type. */
  options: string[];
}

export const MAX_FIELDS = 32;
const NAME = /^[A-Za-z_][A-Za-z0-9_-]{0,63}$/;
const MAX_SCHEMA_BYTES = 16 * 1024;

export type Schema = Record<string, unknown>;

let counter = 0;
export function newField(partial: Partial<BuilderField> = {}): BuilderField {
  counter += 1;
  return {
    key: `f${counter}`,
    name: "",
    type: "text",
    description: "",
    required: false,
    options: [],
    ...partial,
  };
}

/** What is wrong with the fields, by row key; the empty object means they make a schema. */
export function fieldProblems(fields: readonly BuilderField[]): Record<string, string> {
  const problems: Record<string, string> = {};
  const seen = new Set<string>();
  for (const field of fields) {
    const name = field.name.trim();
    if (name === "") problems[field.key] = "Give the field a name.";
    else if (!NAME.test(name))
      problems[field.key] =
        "Use letters, digits, `_` or `-`, starting with a letter or `_` (at most 64).";
    else if (seen.has(name)) problems[field.key] = `Another field is already called ${name}.`;
    else if (field.type === "choice") {
      const options = field.options.map((o) => o.trim());
      if (options.length === 0 || options.some((o) => o === ""))
        problems[field.key] = "A choice needs at least one option, none of them empty.";
      else if (new Set(options).size !== options.length)
        problems[field.key] = "Each option can appear only once.";
    }
    seen.add(name);
  }
  return problems;
}

function propertyOf(field: BuilderField): Schema {
  const property: Schema = {};
  switch (field.type) {
    case "text":
      property.type = "string";
      break;
    case "integer":
    case "number":
    case "boolean":
      property.type = field.type;
      break;
    case "choice":
      property.type = "string";
      property.enum = field.options.map((o) => o.trim());
      break;
    case "text_list":
      property.type = "array";
      property.items = { type: "string" };
      break;
    case "number_list":
      property.type = "array";
      property.items = { type: "number" };
      break;
  }
  const description = field.description.trim();
  if (description) property.description = description;
  return property;
}

/** The schema the fields make, or the problems that stop it. A closed object: a field that is not
 * listed is refused. */
export function toSchema(
  fields: readonly BuilderField[],
): { schema: Schema } | { problems: Record<string, string> } {
  const problems = fieldProblems(fields);
  if (Object.keys(problems).length > 0) return { problems };
  const properties: Record<string, Schema> = {};
  const required: string[] = [];
  for (const field of fields) {
    const name = field.name.trim();
    properties[name] = propertyOf(field);
    if (field.required) required.push(name);
  }
  const schema: Schema = { type: "object", properties };
  if (required.length > 0) schema.required = required;
  schema.additionalProperties = false;
  return { schema };
}

/** Whether the schema is within the server's size cap (16 KB as compact JSON). */
export function withinSizeCap(schema: Schema): boolean {
  return JSON.stringify(schema).length <= MAX_SCHEMA_BYTES;
}

export type FromSchema = { fields: BuilderField[] } | { unsupported: string };

function isRecord(value: unknown): value is Schema {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function only(schema: Schema, allowed: readonly string[], where: string): string | null {
  const extra = Object.keys(schema).find((k) => !allowed.includes(k));
  return extra === undefined
    ? null
    : `${where} uses \`${extra}\`, which the field builder cannot edit`;
}

function fieldOf(name: string, raw: unknown, required: boolean): BuilderField | string {
  if (!isRecord(raw)) return `\`${name}\` is not a schema`;
  const where = `\`${name}\``;
  const bad = only(raw, ["type", "description", "enum", "items"], where);
  if (bad) return bad;
  if (raw.description !== undefined && typeof raw.description !== "string")
    return `${where} has a description that is not text`;
  const description = typeof raw.description === "string" ? raw.description : "";
  const base = { name, description, required, options: [] as string[] };
  const type = raw.type;
  if (type === "string") {
    if (raw.items !== undefined) return `${where} is text with \`items\``;
    if (raw.enum === undefined) return newField({ ...base, type: "text" });
    const options = raw.enum;
    if (
      !Array.isArray(options) ||
      options.length === 0 ||
      options.some((o) => typeof o !== "string")
    )
      return `${where} has an \`enum\` that is not a list of text`;
    return newField({ ...base, type: "choice", options: options as string[] });
  }
  if (raw.enum !== undefined) return `${where} has an \`enum\` the field builder cannot edit`;
  if (type === "integer" || type === "number" || type === "boolean") {
    if (raw.items !== undefined) return `${where} has \`items\` but is not a list`;
    return newField({ ...base, type });
  }
  if (type === "array") {
    const items = raw.items;
    if (!isRecord(items) || Object.keys(items).length !== 1)
      return `${where} is a list of something the field builder cannot edit`;
    if (items.type === "string") return newField({ ...base, type: "text_list" });
    if (items.type === "number") return newField({ ...base, type: "number_list" });
    return `${where} is a list of something the field builder cannot edit`;
  }
  return `${where} has a type the field builder cannot edit`;
}

/** The fields of `schema`, or why the builder cannot edit it. It opens a schema only if it can
 * write the same one back: an object of scalar fields, with `additionalProperties` false or
 * absent (the builder writes `false`). */
export function fromSchema(schema: unknown): FromSchema {
  if (!isRecord(schema)) return { unsupported: "the schema is not an object" };
  if (schema.type !== "object") return { unsupported: "its root is not an object" };
  const bad = only(
    schema,
    ["type", "properties", "required", "additionalProperties"],
    "the schema",
  );
  if (bad) return { unsupported: bad };
  if (schema.additionalProperties !== undefined && schema.additionalProperties !== false)
    return { unsupported: "it allows fields that are not listed" };
  const properties = schema.properties ?? {};
  if (!isRecord(properties)) return { unsupported: "`properties` is not an object" };
  const required = schema.required ?? [];
  if (!Array.isArray(required) || required.some((r) => typeof r !== "string"))
    return { unsupported: "`required` is not a list of names" };
  const names = Object.keys(properties);
  if (required.some((r) => !names.includes(r as string)))
    return { unsupported: "`required` names a field that is not listed" };
  if (names.length > MAX_FIELDS) return { unsupported: `it has more than ${MAX_FIELDS} fields` };
  const fields: BuilderField[] = [];
  for (const name of names) {
    const field = fieldOf(name, properties[name], required.includes(name));
    if (typeof field === "string") return { unsupported: field };
    fields.push(field);
  }
  if (Object.keys(fieldProblems(fields)).length > 0)
    return { unsupported: "a field name is one the field builder cannot write" };
  return { fields };
}

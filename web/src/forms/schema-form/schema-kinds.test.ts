/** The schema-driven form (15.8): every kind, hostile names, limits, real servers' schemas. */
import { expect, test, vi } from "vitest";

import realSchemas from "./fixtures/real-tool-schemas.json";
import runOptions from "./fixtures/run-option-payloads.json";
import {
  MAX_DEPTH,
  MAX_FIELDS,
  defaultValues,
  keyOf,
  parseSchema,
  problems,
  promptDefault,
  toParameters,
  valuesFrom,
  withOffset,
  type FieldSpec,
} from "./schema";

function fieldsOf(schema: unknown, options?: { tool?: boolean; english?: boolean }): FieldSpec[] {
  const parsed = parseSchema(schema, options);
  if ("error" in parsed) throw new Error(parsed.error);
  return parsed.fields;
}

const object = (properties: Record<string, unknown>, required: string[] = []) => ({
  type: "object",
  properties,
  required,
});

const EVERY_KIND = {
  type: "object",
  $defs: {
    point: object({ lat: { type: "number" }, lon: { type: "number" } }, ["lat", "lon"]),
  },
  properties: {
    name: { type: "string" },
    day: { type: "string", format: "date" },
    at: { type: "string", format: "date-time" },
    clock: { type: "string", format: "time" },
    mail: { type: "string", format: "email" },
    site: { type: "string", format: "uri" },
    code: { type: "string", format: "uuid" },
    ids: { type: "array", items: { type: "integer" } },
    ratios: { type: "array", items: { type: "number" } },
    tags: { type: "array", items: { type: "string" } },
    picks: { type: "array", items: { enum: ["a", "b"] } },
    level: { enum: [1, 2, 3] },
    flag: { type: "boolean" },
    fixed: { const: 7 },
    where: { $ref: "#/$defs/point" },
    both: { allOf: [{ $ref: "#/$defs/point" }, object({ alt: { type: "number" } })] },
    items: {
      type: "array",
      items: object({ sku: { type: "string" }, count: { type: "integer" } }, ["sku"]),
    },
    grid: { type: "array", items: { type: "array", items: { type: "integer" } } },
    labels: { type: "object", additionalProperties: { type: "integer" } },
    key: { anyOf: [{ type: "string" }, { type: "integer" }] },
    either: { oneOf: [{ type: "string" }, object({ id: { type: "integer" } }, ["id"])] },
    maybe: { type: ["string", "null"] },
    any: {},
  },
  required: ["name"],
};

const ARGUMENTS = {
  name: "  Ada ",
  day: "2026-03-01",
  at: withOffset("2026-03-01T10:30"),
  clock: "10:30:00",
  mail: "ada@example.com",
  site: "https://example.com/a",
  code: "not-checked",
  ids: [1, -2],
  ratios: [0.5, 3],
  tags: ["x", "y"],
  picks: ["b"],
  level: 2,
  flag: false,
  fixed: 7,
  where: { lat: 1, lon: 2 },
  both: { lat: 1, lon: 2, alt: 3 },
  items: [{ sku: "a", count: 2 }, { sku: "b" }],
  grid: [[1, 2], [3]],
  labels: { one: 1, two: 2 },
  key: 12,
  either: { id: 4 },
  maybe: "m",
  any: { deep: [null, "s"] },
};

test("every kind of value is drawn, and only the one with no type is JSON", () => {
  const fields = fieldsOf(EVERY_KIND, { tool: true });

  expect(Object.fromEntries(fields.map((f) => [f.name, f.kind]))).toEqual({
    name: "string",
    day: "string",
    at: "string",
    clock: "string",
    mail: "string",
    site: "string",
    code: "string",
    ids: "number-list",
    ratios: "number-list",
    tags: "string-list",
    picks: "enum-list",
    level: "enum",
    flag: "boolean",
    fixed: "const",
    where: "group",
    both: "group",
    items: "list",
    grid: "list",
    labels: "map",
    key: "union",
    either: "union",
    maybe: "string",
    any: "json",
  });
});

test("arguments survive the form: filled from, then sent back the same", () => {
  const fields = fieldsOf(EVERY_KIND, { tool: true });
  const values = valuesFrom(fields, ARGUMENTS);

  expect(toParameters(fields, values)).toEqual(ARGUMENTS);
  expect(problems(fields, values)).toEqual([]);
});

test.each([
  ["a list where a number is asked for", { ids: "not a list" }],
  ["a number where text is asked for", { name: 5 }],
  ["a choice that is not offered", { level: 9 }],
  ["a list item of the wrong shape", { items: ["bare"] }],
  ["a kind no variant takes", { key: true }],
  ["null for a plain number list", { ids: null }],
  ["an argument the schema does not name", { surprise: { a: 1 } }],
  ["a time with seconds", { clock: "10:30:15" }],
  ["a date and time in another zone", { at: "2026-03-01T10:30:00+05:45" }],
])("a saved value the form cannot hold exactly is kept as it was: %s", (_, saved) => {
  const fields = fieldsOf(EVERY_KIND, { tool: true });
  const args = { name: "n", ...saved };

  expect(toParameters(fields, valuesFrom(fields, args))).toEqual(args);
});

test("an untouched optional field is not sent", () => {
  const fields = fieldsOf(EVERY_KIND, { tool: true });

  expect(toParameters(fields, defaultValues(fields))).toEqual({});
});

test("an optional group that is off neither sends nor blocks; on, its fields are required", () => {
  const fields = fieldsOf(object({ filter: object({ field: { type: "string" } }, ["field"]) }), {
    tool: true,
  });
  const [filter] = [keyOf(fields, "filter")!];
  const values = defaultValues(fields);

  expect(problems(fields, values)).toEqual([]);
  expect(toParameters(fields, values)).toEqual({});

  const on = { [filter]: { ...(values[filter] as object), on: true } };
  expect(problems(fields, on).map((i) => i.message)).toEqual(["Field is required."]);
});

test("a required list, and a required group inside it, block until filled", () => {
  const fields = fieldsOf(
    object({ basket: { type: "array", items: object({ sku: { type: "string" } }, ["sku"]) } }, [
      "basket",
    ]),
    { tool: true },
  );
  const values = defaultValues(fields);

  expect(problems(fields, values).map((i) => i.path.join("."))).toEqual(["f0.items.0.v.f0"]);
  expect(problems(fields, { f0: { items: [] } }).map((i) => i.message)).toEqual([
    "Add at least 1.",
  ]);
});

test("a property's name is never read as a path or a prototype", () => {
  const properties = JSON.parse(
    '{"a.b":{"type":"string"},"items[0]":{"type":"string"},"__proto__":{"type":"string"},' +
      '"constructor":{"type":"string"},"toString":{"type":"string"}}',
  ) as Record<string, unknown>;
  const fields = fieldsOf(object(properties), { tool: true });
  const args = JSON.parse(
    '{"a.b":"1","items[0]":"2","__proto__":"3","constructor":"4","toString":"5"}',
  ) as Record<string, unknown>;

  const sent = toParameters(fields, valuesFrom(fields, args));

  expect(Object.keys(sent)).toEqual(["a.b", "items[0]", "__proto__", "constructor", "toString"]);
  expect(Object.values(sent)).toEqual(["1", "2", "3", "4", "5"]);
  expect(Object.getPrototypeOf(sent)).toBe(Object.prototype);
  expect(toParameters(fields, defaultValues(fields))).toEqual({});
  expect(toParameters(fields, valuesFrom(fields, {}))).toEqual({});
});

test("a schema that refers to itself stops with a JSON field", () => {
  const fields = fieldsOf({
    type: "object",
    $defs: { node: object({ next: { $ref: "#/$defs/node" }, v: { type: "string" } }) },
    properties: { head: { $ref: "#/$defs/node" } },
  });
  const head = fields[0]!;

  expect(head.kind === "group" && head.fields[0]).toMatchObject({
    kind: "json",
    reason: "it refers to itself",
  });
});

test("a schema past the limits is JSON from there on", () => {
  let deep: unknown = { type: "string" };
  for (let i = 0; i <= MAX_DEPTH + 1; i++) deep = object({ in: deep });
  let at = fieldsOf(object({ top: deep }))[0]!;
  let levels = 1;
  while (at.kind === "group") {
    at = at.fields[0]!;
    levels += 1;
  }
  expect([at.kind, levels]).toEqual(["json", MAX_DEPTH]);

  const many = Object.fromEntries(
    Array.from({ length: MAX_FIELDS + 5 }, (_, i) => [`p${i}`, { type: "string" }]),
  );
  const fields = fieldsOf(object(many));
  expect(fields.filter((f) => f.kind === "string")).toHaveLength(MAX_FIELDS);
  expect(fields.filter((f) => f.kind === "json")).toHaveLength(5);
});

function count(fields: FieldSpec[]): { all: number; json: string[] } {
  const total = { all: 0, json: [] as string[] };
  for (const f of fields) {
    total.all += 1;
    if (f.kind === "json") total.json.push(`${f.name} (${f.reason})`);
    const inner =
      f.kind === "group"
        ? f.fields
        : f.kind === "list" || f.kind === "map"
          ? [f.item]
          : f.kind === "union"
            ? f.variants
            : [];
    const below = count(inner);
    total.all += below.all;
    total.json.push(...below.json);
  }
  return total;
}

const REAL = realSchemas.servers.flatMap((s) =>
  s.tools.map((t) => ({ server: s.server, tool: t.name, schema: t.input_schema as unknown })),
);

test("all 95 real schemas give a form, and none falls back for the whole tool", () => {
  expect(REAL).toHaveLength(95);
  let all = 0;
  const json: string[] = [];
  for (const { server, tool, schema } of REAL) {
    const fields = fieldsOf(schema, { tool: true, english: true });
    const found = count(fields);
    all += found.all;
    json.push(...found.json.map((j) => `${server} ${tool}: ${j}`));
    // A form nobody touched can be read without a throw.
    const values = defaultValues(fields);
    problems(fields, values);
    toParameters(fields, values);
  }

  console.log(`${json.length} of ${all} fields are typed as JSON:\n${json.join("\n")}`);
  expect(json.length).toBeLessThan(all / 20);
});

function languages(server: string) {
  const seen = new Set<string>();
  for (const { server: from, schema } of REAL) {
    if (!from.includes(server)) continue;
    const fields = fieldsOf(schema, { tool: true, english: true });
    const values = toParameters(fields, defaultValues(fields));
    for (const f of fields) {
      if (!/^(lang|language|locale)$/i.test(f.name)) continue;
      seen.add(`${f.name}=${String(values[f.name] ?? "")}`);
    }
  }
  return [...seen].sort();
}

test.each([
  ["wherbi", ["locale=en-NL"]],
  ["open-meteo", ["language=en"]],
  ["kiwi", ["locale=en"]],
  ["meteoswiss", ["language=en"]],
  ["learn.microsoft", ["language="]],
  ["context7", ["language="]],
  ["pubmed", ["language="]],
  ["openlibrary", ["language="]],
])("language arguments of %s start as expected", (server, expected) => {
  expect(languages(server)).toEqual(expected);
});

test("without the console's English, a language argument keeps the schema's default", () => {
  const { schema } = REAL.find((t) => t.server.includes("meteoswiss") && t.tool === "search")!;

  // What a workflow node and a run's options read.
  const fields = fieldsOf(schema, { tool: true });

  expect(toParameters(fields, defaultValues(fields))).toMatchObject({ language: "de" });
});

test.each([
  ["lang", "", "en"],
  ["user_locale", "", "en"],
  ["outputLanguage", "An ISO 639-1 code.", "en"],
  ["language", "A two-letter code such as 'de'.", "en"],
  ["language", "The programming language.", undefined],
  ["lang", "Filter results by language code.", undefined],
  ["language", "Which language.", undefined],
  ["slang", "ISO 639", undefined],
])("a prompt argument %s (%s) starts as %s", (name, description, expected) => {
  expect(promptDefault(name, description)).toBe(expected);
});

test.each(runOptions)(
  "the options of $id are sent as they were before the form changed",
  ({ schema, filled, untouched, payload }) => {
    const fields = fieldsOf(schema);
    const values = Object.fromEntries(
      Object.entries(filled).map(([name, v]) => [keyOf(fields, name)!, v]),
    );

    expect(JSON.stringify(toParameters(fields, defaultValues(fields)))).toBe(untouched);
    expect(JSON.stringify(toParameters(fields, values))).toBe(payload);
  },
);

test("a default of null is no default: nothing filled in, nothing sent", () => {
  const orNull = (kind: object) => ({ anyOf: [kind, { type: "null" }], default: null });
  const fields = fieldsOf(
    object({
      filter: orNull(object({ q: { type: "string" } }, ["q"])),
      ids: orNull({ type: "array", items: { type: "integer" } }),
      m: orNull({ type: "object", additionalProperties: { type: "string" } }),
      u: { anyOf: [{ type: "string" }, { type: "integer" }, { type: "null" }], default: null },
      any: { default: null },
      rows: orNull({ type: "array", items: object({ a: { type: "string" } }) }),
    }),
    { tool: true },
  );
  const values = defaultValues(fields);

  expect(fields.map((f) => f.kind)).toEqual([
    "group",
    "number-list",
    "map",
    "union",
    "json",
    "list",
  ]);
  expect(problems(fields, values)).toEqual([]);
  expect(toParameters(fields, values)).toEqual({});
});

test("a saved value that leaves out a defaulted field is still drawn as a form", () => {
  const item = object({ sku: { type: "string" }, count: { type: "integer", default: 1 } });
  const fields = fieldsOf(object({ items: { type: "array", items: item }, one: item }), {
    tool: true,
  });
  const values = valuesFrom(fields, { items: [{ sku: "a" }], one: { sku: "b" } });

  expect(JSON.stringify(values)).not.toContain('"raw"');
  expect(toParameters(fields, values)).toEqual({
    items: [{ sku: "a", count: 1 }],
    one: { sku: "b", count: 1 },
  });
});

test("a saved object takes the kind that has its names, and none keeps one out of sight", () => {
  const byName = object({ name: { type: "string" } }, ["name"]);
  const byId = object({ id: { type: "integer" } }, ["id"]);
  const fields = fieldsOf(object({ t: { oneOf: [byName, byId] }, g: byName }), { tool: true });

  const values = valuesFrom(fields, { t: { id: 4 } });
  expect(values.f0).toMatchObject({ kind: "1", v1: { f0: "4" } });
  expect(toParameters(fields, values)).toEqual({ t: { id: 4 } });

  const odd = { t: { id: 4, more: true }, g: { name: "n", more: 1 } };
  const kept = valuesFrom(fields, odd);
  expect(kept.f0).toHaveProperty("raw");
  expect(kept.f1).toHaveProperty("raw");
  expect(toParameters(fields, kept)).toEqual(odd);
});

test("a schema that multiplies itself by reference is given up on, quickly", () => {
  const $defs: Record<string, unknown> = { d0: object({ a: { type: "string" } }, ["a"]) };
  for (let i = 1; i <= 40; i++) {
    const below = { $ref: `#/$defs/d${i - 1}` };
    $defs[`d${i}`] = { allOf: [below, below] };
  }
  const fields = fieldsOf({ type: "object", $defs, properties: { x: { $ref: "#/$defs/d40" } } });

  expect(fields[0]).toMatchObject({ kind: "json", reason: "it combines too many schemas" });
});

test("English does not come from the browser", () => {
  vi.stubGlobal("navigator", { language: "fr-FR", languages: ["fr-FR"] });
  const fields = fieldsOf(object({ lang: { type: "string" } }), { tool: true, english: true });

  expect(toParameters(fields, defaultValues(fields))).toEqual({ lang: "en" });
  vi.unstubAllGlobals();
});

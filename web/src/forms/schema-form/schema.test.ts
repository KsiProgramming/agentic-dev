import { expect, test } from "vitest";

import {
  defaultValues,
  keyOf,
  parameterErrors,
  parseSchema,
  toParameters,
  toZod,
  type FieldSpec,
} from "./schema";

/** The schema Pydantic makes for the docs template's options (`DocsParams`). */
const DOCS = {
  additionalProperties: false,
  description: "The options of a docs run.",
  properties: {
    output_dir: {
      default: "docs",
      description: "Where the docs are written, relative to the repository root.",
      maxLength: 100,
      pattern: "^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*/?$",
      title: "Output Dir",
      type: "string",
    },
    include: {
      anyOf: [
        {
          items: { maxLength: 200, minLength: 1, type: "string" },
          maxItems: 20,
          type: "array",
        },
        { type: "null" },
      ],
      default: null,
      description: "Glob patterns over module paths.",
      title: "Include",
    },
    extra_instructions: {
      anyOf: [{ maxLength: 2000, type: "string" }, { type: "null" }],
      default: null,
      description: "Preferences for every agent of the run.",
      title: "Extra Instructions",
    },
  },
  title: "DocsParams",
  type: "object",
};

function fieldsOf(schema: unknown): FieldSpec[] {
  const parsed = parseSchema(schema);
  if ("error" in parsed) throw new Error(parsed.error);
  return parsed.fields;
}

/** Form values by option name, as the form keys them (by position). */
function named(fields: FieldSpec[], values: Record<string, unknown>) {
  return Object.fromEntries(Object.entries(values).map(([n, v]) => [keyOf(fields, n)!, v]));
}

/** `values` as a reader would write them, checked: `name: message` for each error. */
function errorsOf(fields: FieldSpec[], values: Record<string, unknown>) {
  const result = toZod(fields).safeParse(named(fields, values));
  if (result.success) return [];
  const name = (key: PropertyKey | undefined) => fields.find((f) => f.key === key)?.name;
  return result.error.issues.map((i) => `${name(i.path[0])}: ${i.message}`);
}

test("the docs template's options become a text field, a list and a long text", () => {
  const fields = fieldsOf(DOCS);

  expect(fields.map((f) => [f.name, f.kind, f.label, f.required])).toEqual([
    ["output_dir", "string", "Output dir", false],
    ["include", "string-list", "Include", false],
    ["extra_instructions", "string", "Extra instructions", false],
  ]);
  expect(fields[0]).toMatchObject({ multiline: false, maxLength: 100, default: "docs" });
  expect(fields[1]).toMatchObject({ maxItems: 20, itemMaxLength: 200 });
  expect(fields[2]).toMatchObject({ multiline: true });
  expect(defaultValues(fields)).toEqual(
    named(fields, { output_dir: "docs", include: "", extra_instructions: "" }),
  );
});

test("enums, booleans and required fields are supported", () => {
  const fields = fieldsOf({
    type: "object",
    required: ["tone"],
    properties: {
      tone: { type: "string", enum: ["formal", "casual"], title: "Tone" },
      dry_run: { type: "boolean", default: true, title: "Dry Run" },
    },
  });

  expect(fields).toMatchObject([
    { kind: "enum", required: true, options: ["formal", "casual"] },
    { kind: "boolean", default: true, label: "Dry run" },
  ]);
  expect(errorsOf(fields, { tone: "", dry_run: false })).toEqual([
    "tone: Pick one of the options.",
  ]);
  expect(errorsOf(fields, { tone: "casual", dry_run: false })).toEqual([]);
});

test.each([
  [{ type: "object" }, "json", "it takes any names and values"],
  [{ $ref: "https://example.com/schema.json" }, "json", "it refers to another document"],
  [{ not: { type: "string" } }, "json", "it depends on a condition"],
  [{ description: "Anything." }, "json", "it has no type"],
])("one value the form cannot draw is a JSON field, not the whole form", (n, kind, reason) => {
  const fields = fieldsOf({ type: "object", properties: { n, other: { type: "string" } } });

  expect(fields).toMatchObject([
    { name: "n", kind, reason },
    { name: "other", kind: "string" },
  ]);
});

test.each([
  [{ type: "array" }, "not an object"],
  [null, "not an object"],
  [{ type: "object", additionalProperties: { type: "string" } }, "any names and values"],
])("only a schema whose root is not an object is refused", (schema, reason) => {
  const parsed = parseSchema(schema);

  expect("error" in parsed && parsed.error).toContain(reason);
});

test("values are checked against the schema's limits", () => {
  const fields = fieldsOf(DOCS);
  const errors = (values: Record<string, string>) =>
    errorsOf(fields, { output_dir: "docs", include: "", extra_instructions: "", ...values });

  expect(errors({})).toEqual([]);
  expect(errors({ output_dir: "my docs" })).toEqual([
    "output_dir: This is not in the expected format.",
  ]);
  expect(errors({ output_dir: "d".repeat(101) })).toEqual([
    "output_dir: Use at most 100 characters.",
  ]);
  expect(errors({ include: Array.from({ length: 21 }, (_, i) => `p${i}`).join("\n") })).toEqual([
    "include: Use at most 20 lines.",
  ]);
  expect(errors({ include: "x".repeat(201) })).toEqual([
    "include: Each line can have at most 200 characters.",
  ]);
});

test("parameters leave out empty optional fields, so the server applies its defaults", () => {
  const fields = fieldsOf(DOCS);

  expect(
    toParameters(
      fields,
      named(fields, {
        output_dir: " site ",
        include: "packages/*\n\n web \n",
        extra_instructions: "  ",
      }),
    ),
  ).toEqual({ output_dir: "site", include: ["packages/*", "web"] });
});

test("a refused run's option errors are read by option name", () => {
  const message =
    "Value error, parameters.output_dir: String should match pattern; parameters.include.0: " +
    "String should have at least 1 character; parameters.output_dir: second";

  expect(parameterErrors(message)).toEqual({
    byField: {
      output_dir: "String should match pattern",
      include: "String should have at least 1 character",
    },
    rest: null,
  });
  expect(parameterErrors("Value error, unknown template 'x'")).toEqual({
    byField: {},
    rest: "unknown template 'x'",
  });
});

/** The parts of the audit template's options (`AuditParams`) that use a list of choices and a
 * whole number. */
const AUDIT = {
  type: "object",
  properties: {
    checks: {
      default: ["lint", "secrets", "security"],
      items: { enum: ["lint", "secrets", "security"], type: "string" },
      maxItems: 3,
      minItems: 1,
      title: "Checks",
      type: "array",
    },
    reviewers: { default: 1, maximum: 3, minimum: 1, title: "Reviewers", type: "integer" },
    report_model: {
      anyOf: [{ enum: ["claude-opus-5-5", "claude-haiku-5-5"], type: "string" }, { type: "null" }],
      default: null,
      title: "Report Model",
    },
  },
};

test("a list of choices is checkboxes and a whole number is a number field", () => {
  const fields = fieldsOf(AUDIT);

  expect(fields.map((f) => [f.name, f.kind, f.required])).toEqual([
    ["checks", "enum-list", false],
    ["reviewers", "integer", false],
    ["report_model", "enum", false],
  ]);
  expect(defaultValues(fields)).toEqual(
    named(fields, { checks: "lint\nsecrets\nsecurity", reviewers: "1", report_model: "" }),
  );
});

test("choices and whole numbers are checked and sent as a list and a number", () => {
  const fields = fieldsOf(AUDIT);
  const errors = (values: Record<string, string>) =>
    errorsOf(fields, { checks: "lint", reviewers: "1", report_model: "", ...values });

  expect(errors({})).toEqual([]);
  expect(errors({ checks: "" })).toEqual(["checks: Pick at least one."]);
  expect(errors({ reviewers: "4" })).toEqual(["reviewers: Use 3 or less."]);
  expect(errors({ reviewers: "0" })).toEqual(["reviewers: Use 1 or more."]);
  expect(errors({ reviewers: "1.5" })).toEqual(["reviewers: Enter a whole number."]);
  const values = { checks: "security\nlint", reviewers: " 2 ", report_model: "" };
  expect(toParameters(fields, named(fields, values))).toEqual({
    checks: ["lint", "security"],
    reviewers: 2,
  });
});

test("a number is any finite number, checked and sent as one, and left out when empty", () => {
  const fields = fieldsOf({
    type: "object",
    properties: {
      rate: { type: "number", minimum: 0, maximum: 10, default: 0.2 },
      scale: { anyOf: [{ type: "number" }, { type: "null" }] },
    },
    required: ["rate"],
  });
  expect(fields.map((f) => [f.name, f.kind, f.required])).toEqual([
    ["rate", "number", true],
    ["scale", "number", false],
  ]);
  expect(defaultValues(fields)).toEqual(named(fields, { rate: "0.2", scale: "" }));

  const errors = (rate: string) =>
    errorsOf(fields, { rate, scale: "" }).map((e) => e.replace("rate: ", ""));
  expect(errors("1.5")).toEqual([]);
  expect(errors("-0")).toEqual([]);
  expect(errors("1e1")).toEqual([]);
  expect(errors("11")).toEqual(["Use 10 or less."]);
  expect(errors("0x10")).toEqual(["Enter a number."]);
  expect(errors("Infinity")).toEqual(["Enter a number."]);
  expect(errors("")).toEqual(["Rate is required."]);
  expect(toParameters(fields, named(fields, { rate: " 1.5 ", scale: "" }))).toEqual({ rate: 1.5 });
});

"use client";

import { ChevronRightIcon } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

import { JsonView, parseJson } from "@/components/json-view";
import { InlineMarkup, LINK_CLASS, UntrustedMarkdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useClipped } from "@/components/use-clipped";
import { cn } from "@/lib/utils";

/**
 * Data from another system (a tool's answer), drawn for reading: labelled fields, a list of
 * objects as a table from `md` and cards below, a list of plain values as a list. Labels and
 * descriptions come from the schema, else from the names. Everything is text: no HTML, no images,
 * and only a whole `http(s)` address is a link.
 */

/** Deeper than this, a value is shown as JSON. */
const MAX_LEVELS = 4;
/** A field's description longer than this is left to the output schema: under every value it
 * buries them. */
const MAX_HELP = 160;
/** A list shows this many entries until asked for all of them. */
const SHOWN = 50;

type Json = Record<string, unknown>;

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `object[name]` only when it is the object's own: a server may name a key `constructor`. */
function own(object: unknown, name: string): unknown {
  return isObject(object) ? Object.getOwnPropertyDescriptor(object, name)?.value : undefined;
}

/** The part of the schema that describes a value: local `$ref` and "X or null" followed. */
function described(root: unknown, schema: unknown, seen = 0): unknown {
  if (!isObject(schema) || seen > 10) return schema;
  const ref = schema.$ref;
  if (typeof ref === "string" && ref.startsWith("#/")) {
    let at: unknown = root;
    for (const part of ref.slice(2).split("/")) {
      at = own(at, part.replaceAll("~1", "/").replaceAll("~0", "~"));
    }
    return described(root, at, seen + 1);
  }
  const several = schema.anyOf ?? schema.oneOf ?? schema.allOf;
  if (Array.isArray(several)) {
    const kinds = several.filter((s) => isObject(s) && s.type !== "null");
    if (kinds.length === 1) return described(root, kinds[0], seen + 1);
  }
  return schema;
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** `nextPageURL` → "Next page URL". */
function fromName(name: string): string {
  const words = name
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .split(" ")
    .map((word) => (/^[A-Z][a-z]+$/.test(word) ? word.toLowerCase() : word));
  return capital(words.join(" ").trim()) || name;
}

interface Context {
  root: unknown;
  /** Inside a list of records, where a row must stay easy to scan. */
  compact?: boolean;
  of?: string;
}

/** In a record, a longer text shows its first lines until asked for. */
const LONG_CELL = 140;

function Clamped({ text, of }: { text: string; of?: string }) {
  const [open, setOpen] = useState(false);
  const [box, clipped] = useClipped<HTMLSpanElement>(open, true);
  const id = useId();
  return (
    <span className="flex min-w-0 flex-col items-start">
      <span
        ref={box}
        id={id}
        className={cn("break-words whitespace-pre-wrap", !open && "line-clamp-3")}
      >
        {text}
      </span>
      {clipped ? (
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-6 p-0 text-caption"
          aria-label={`${open ? "Show less" : "Show more"}${of ? ` of ${of}` : ""}`}
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          {open ? "Show less" : "Show more"}
        </Button>
      ) : null}
    </span>
  );
}

/** `price_max`, `nextPage`: a field's name. A path, a constant or a brand is data as it is. */
const FIELD_NAME = /^([a-z]{2,}|[A-Z][a-z]+)([_-]?[A-Za-z0-9]+)*$/;

function property(context: Context, schema: unknown, name: string) {
  const at = described(context.root, schema);
  const found = described(context.root, own(own(at, "properties"), name));
  const entry = described(context.root, own(at, "additionalProperties"));
  const inner = found ?? entry;
  const title = own(found, "title");
  const description = own(found, "description");
  return {
    schema: inner,
    // A map's names are data.
    label:
      typeof title === "string" && title
        ? title
        : (found !== undefined || !isObject(entry)) && FIELD_NAME.test(name)
          ? fromName(name)
          : name,
    description: typeof description === "string" ? description : undefined,
  };
}

const itemsOf = (context: Context, schema: unknown) =>
  described(context.root, own(described(context.root, schema), "items"));

/** A JSON object or array sent as a string is drawn as what it is. */
function unwrapped(value: unknown): unknown {
  if (typeof value !== "string") return value;
  return parseJson(value) ?? value;
}

const isNested = (value: unknown) => typeof value === "object" && value !== null;

const ADDRESS = /^https?:\/\/\S+$/i;
/** A column wide enough to read: a paragraph in a narrow one is screens tall. */
const widthFor = (value: unknown) =>
  typeof value === "string" && value.length > LONG_CELL && !ADDRESS.test(value)
    ? "min-w-72"
    : undefined;
/** A `#` line can be a comment in code or YAML, which must stay as written. A document opens with
 * one and also has a blank line under it, a deeper heading or a link. */
const TITLED = /^#{1,6} [^\n]*\n/;
const MARKDOWN_SIGN = /^#{1,6} [^\n]*\n[ \t\r]*\n|\n#{2,6} |\]\(https?:\/\//;
const isDocument = (value: unknown) =>
  typeof value === "string" && TITLED.test(value) && MARKDOWN_SIGN.test(value);

function Scalar({
  value,
  compact,
  of,
}: {
  value: unknown;
  compact?: boolean;
  /** The column or field the value is in, for the name of its "Show more". */
  of?: string;
}) {
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted-foreground">{value === "" ? "Empty" : "None"}</span>;
  }
  if (typeof value === "boolean") return <span>{value ? "Yes" : "No"}</span>;
  const text = String(value);
  if (typeof value === "string" && ADDRESS.test(text)) {
    return (
      <a
        href={text}
        target="_blank"
        rel="noreferrer"
        // In a record an address keeps to one line: all of it is still the link's text.
        title={compact ? text : undefined}
        className={cn(LINK_CLASS, compact ? "block max-w-64 truncate" : "break-all")}
      >
        {text}
      </a>
    );
  }
  // A whole document in a field (a page's content) is drawn, not shown as source.
  if (isDocument(value)) {
    return <UntrustedMarkdown text={text} htmlAsText document />;
  }
  if (compact && text.length > LONG_CELL) return <Clamped text={text} of={of} />;
  return <span className="break-words whitespace-pre-wrap">{text}</span>;
}

/** The first entries of a long list, and the button for the rest. */
function useShown<T>(entries: T[]) {
  const [all, setAll] = useState(false);
  const more =
    !all && entries.length > SHOWN ? (
      <div>
        <Button type="button" variant="outline" size="sm" onClick={() => setAll(true)}>
          Show all {entries.length}
        </Button>
      </div>
    ) : null;
  return { shown: all ? entries : entries.slice(0, SHOWN), more };
}

interface Props {
  value: unknown;
  schema: unknown;
  context: Context;
  level: number;
}

function Value({ value: sent, schema, context, level }: Props): ReactNode {
  const value = unwrapped(sent);
  if (!isNested(value)) return <Scalar value={value} compact={context.compact} of={context.of} />;
  const entries = Array.isArray(value) ? value : Object.keys(value as Json);
  if (entries.length === 0) {
    return <span className="text-muted-foreground">{Array.isArray(value) ? "None" : "Empty"}</span>;
  }
  if (level > MAX_LEVELS) return <JsonView value={value} openDepth={1} />;
  const props = { schema, context, level };
  if (!Array.isArray(value)) return <Fields value={value as Json} {...props} />;
  return value.every((v) => isObject(unwrapped(v))) ? (
    <Records rows={value.map((v) => unwrapped(v) as Json)} {...props} />
  ) : (
    <List values={value} {...props} />
  );
}

function Fields({
  value,
  schema,
  context,
  level,
  help = true,
}: Omit<Props, "value"> & { value: Json; help?: boolean }) {
  return (
    <dl className="flex min-w-0 flex-col gap-2">
      {Object.entries(value).map(([name, child]) => {
        const field = property(context, schema, name);
        const nested = isNested(unwrapped(child));
        return (
          <div
            key={name}
            className={
              nested
                ? "flex min-w-0 flex-col gap-1"
                : "grid min-w-0 gap-x-3 sm:grid-cols-[12rem_1fr]"
            }
          >
            <dt className="min-w-0 text-caption break-words text-muted-foreground">
              {field.label}
            </dt>
            <dd
              className={
                nested
                  ? "min-w-0 border-l border-divider pl-3 text-body"
                  : "max-w-prose min-w-0 text-body"
              }
            >
              <Value
                value={child}
                schema={field.schema}
                context={{ ...context, of: field.label }}
                level={level + 1}
              />
            </dd>
            {help && field.description && field.description.length <= MAX_HELP ? (
              // Under the value and across both columns: in the label's column it is a tall strip.
              <dd className="max-w-prose text-caption text-foreground-secondary sm:col-span-2">
                <InlineMarkup text={field.description} />
              </dd>
            ) : null}
          </div>
        );
      })}
    </dl>
  );
}

function List({ values, schema, context, level }: Omit<Props, "value"> & { values: unknown[] }) {
  const { shown, more } = useShown(values);
  const items = itemsOf(context, schema);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <ul className="flex list-disc flex-col gap-1 pl-5 text-body">
        {shown.map((value, i) => (
          <li key={i} className="min-w-0">
            <Value value={value} schema={items} context={context} level={level + 1} />
          </li>
        ))}
      </ul>
      {more}
    </div>
  );
}

/** How many levels of objects and lists a value holds. */
function depthOf(value: unknown, stop: number): number {
  const inner = unwrapped(value);
  if (!isNested(inner) || stop === 0) return 0;
  return 1 + Math.max(0, ...Object.values(inner as Json).map((v) => depthOf(v, stop - 1)));
}

/** The rows of the data's first list of records that is drawn as a table, if it has one. */
function tableRows(value: unknown, level = 1): Json[] | null {
  const inner = unwrapped(value);
  if (!isNested(inner) || level > MAX_LEVELS) return null;
  if (Array.isArray(inner)) {
    const rows = inner.map(unwrapped);
    if (rows.length > 0 && rows.every(isObject)) {
      const table =
        rows.some((row) => Object.keys(row).length > 0) &&
        !rows.some((row) => Object.values(row).some(isDocument));
      return table ? rows : null;
    }
  }
  for (const child of Object.values(inner as Json)) {
    const rows = tableRows(child, level + 1);
    if (rows) return rows;
  }
  return null;
}

/** How many of a table's values are looked for in the text, and the share that must be there. */
const [SAMPLED, RESTATED] = [200, 0.6];

/**
 * Whether the text only writes out what a table of the data shows: most of its values are in it.
 * A text that says something else (an answer beside its sources, a note on what was cut) does not.
 */
export function restatesTable(text: string, data: unknown): boolean {
  const values = (tableRows(data) ?? [])
    .flatMap((row) => Object.values(row))
    .filter((v) => typeof v === "number" || typeof v === "string")
    .map(String)
    .filter((v) => v !== "")
    .slice(0, SAMPLED);
  if (values.length < 3) return false;
  return values.filter((v) => text.includes(v)).length >= values.length * RESTATED;
}

/** What a row is known by: its column comes first. */
const IDENTITY = ["name", "title", "label", "key", "id"];

/** Identifying columns, then the short ones, then long prose. */
function ranked(rows: Json[], name: string): number {
  const at = IDENTITY.indexOf(name.toLowerCase());
  if (at >= 0) return at;
  const prose = rows.some((row) => {
    const value = own(row, name);
    return typeof value === "string" && value.length > LONG_CELL && !ADDRESS.test(value);
  });
  return IDENTITY.length + (prose ? 1 : 0);
}

/** "3 items", "2 fields": what a cell says of a nested value. */
function counted(value: unknown): string {
  const [n, what] = Array.isArray(value)
    ? [value.length, "item"]
    : [Object.keys(value as Json).length, "field"];
  return `${n} ${what}${n === 1 ? "" : "s"}`;
}

function Records({ rows, schema, context, level }: Omit<Props, "value"> & { rows: Json[] }) {
  const { shown, more } = useShown(rows);
  const items = itemsOf(context, schema);
  const names = [...new Set(rows.flatMap((row) => Object.keys(row)))].sort(
    (a, b) => ranked(rows, a) - ranked(rows, b),
  );
  if (names.length === 0) return <span className="text-muted-foreground">Empty</span>;
  const columns = names.map((name) => ({ name, ...property(context, items, name) }));
  const inRecords = { ...context, compact: true };
  // Deeper than this, a value is drawn as JSON, which never goes in a table: cards then. A whole
  // document makes a narrow column that is screens tall, so it gets a card too.
  const flat =
    level + depthOf(rows, MAX_LEVELS + 3) - 2 <= MAX_LEVELS &&
    !rows.some((row) => Object.values(row).some(isDocument));
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {flat ? (
        <div className="hidden min-w-0 overflow-x-auto rounded-md border border-border md:block">
          <Table>
            <TableHeader>
              <TableRow>
                {columns.map((column) => (
                  <TableHead key={column.name} title={column.description}>
                    {column.label}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((row, i) => (
                <Row key={i} row={row} columns={columns} context={inRecords} level={level} />
              ))}
            </TableBody>
          </Table>
        </div>
      ) : null}
      <ul className={`flex min-w-0 flex-col gap-2 ${flat ? "md:hidden" : ""}`}>
        {shown.map((row, i) => (
          <li key={i} className="min-w-0 rounded-md border border-border p-3">
            <Fields
              value={Object.fromEntries(
                names.filter((n) => Object.hasOwn(row, n)).map((n) => [n, own(row, n)]),
              )}
              schema={items}
              context={inRecords}
              level={level + 1}
              help={false}
            />
          </li>
        ))}
      </ul>
      {more}
    </div>
  );
}

function Row({
  row,
  columns,
  context,
  level,
}: {
  row: Json;
  columns: { name: string; label: string; schema: unknown }[];
  context: Context;
  level: number;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const nested = columns.filter((c) => {
    const value = unwrapped(own(row, c.name));
    return isNested(value) && Object.keys(value as Json).length > 0;
  });
  return (
    <>
      <TableRow>
        {columns.map((column) => {
          const sent = own(row, column.name);
          const value = unwrapped(sent);
          return (
            <TableCell
              key={column.name}
              className={cn(
                "max-w-96 min-w-24 align-top break-words whitespace-normal",
                widthFor(value),
              )}
            >
              {sent === undefined ? null : nested.includes(column) ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-expanded={open}
                  aria-controls={open ? id : undefined}
                  onClick={() => setOpen(!open)}
                >
                  <ChevronRightIcon
                    aria-hidden="true"
                    data-icon="inline-start"
                    className={open ? "rotate-90" : undefined}
                  />
                  {counted(value)}
                </Button>
              ) : (
                <Value
                  value={sent}
                  schema={column.schema}
                  context={{ ...context, of: column.label }}
                  level={level + 1}
                />
              )}
            </TableCell>
          );
        })}
      </TableRow>
      {open ? (
        <TableRow id={id}>
          <TableCell colSpan={columns.length} className="bg-surface-subtle whitespace-normal">
            <div className="flex min-w-0 flex-col gap-3">
              {nested.map((column) => (
                <div key={column.name} className="flex min-w-0 flex-col gap-1">
                  <span className="text-caption text-muted-foreground">{column.label}</span>
                  <Value
                    value={own(row, column.name)}
                    schema={column.schema}
                    context={context}
                    level={level + 1}
                  />
                </div>
              ))}
            </div>
          </TableCell>
        </TableRow>
      ) : null}
    </>
  );
}

export function DataView({ value, schema }: { value: unknown; schema?: unknown }) {
  return (
    <div data-testid="data-view" className="flex min-w-0 flex-col gap-2 text-foreground">
      <Value value={value} schema={schema} context={{ root: schema }} level={1} />
    </div>
  );
}

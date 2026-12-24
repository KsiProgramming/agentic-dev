/**
 * The parameters of a published template (15.2), in the browser: which fields of a workflow a
 * parameter may set, and the kind of value each takes. The publish dialog lists them from the node
 * manifests, and the engine (`agentic_engine.templates.parameters`) checks the same rules when the
 * template is published; `schemas/fixtures/template-parameters.json` is read by a test on each
 * side so the two cannot drift. Pure.
 */
import type { NodeManifest } from "@/workflows/node-types";

type Json = Record<string, unknown>;

export type KindName =
  "text" | "long_text" | "text_list" | "choice" | "choice_list" | "integer" | "boolean";

/** The kind of value a field takes, as the run sheet draws it. */
export interface Kind {
  kind: KindName;
  options?: string[];
  minimum?: number;
  maximum?: number;
  min_length?: number;
  max_length?: number;
}

export type RefusalCode =
  | "parameter_unknown_node"
  | "parameter_invalid_path"
  | "parameter_path_not_allowed"
  | "parameter_kind_unsupported";

export interface Refusal {
  refused: RefusalCode;
  message: string;
}

export interface Target {
  node_id: string | null;
  path: string;
}

/** What each kind of node lets a parameter set (`[]` stands for any list index; `args.` is every
 * argument of a tool node, `instructions_from.arguments.` every argument of an agent's team
 * prompt). The engine's `BINDABLE`; anything else is refused. */
export const BINDABLE: Record<string, readonly string[]> = {
  agent: ["role", "instructions", "model", "instructions_from.arguments."],
  tool: ["args."],
  router: ["classifier.instructions", "classifier.model", "routes[].description"],
  loop: ["max_iterations"],
  orchestrator: ["hub.role", "hub.instructions", "hub.model"],
  reduce: ["strategy", "separator", "agent.instructions", "agent.model"],
};

/** The document's own params a parameter may set. */
export const DOCUMENT_BINDABLE = ["name", "description"] as const;

/** A tool node that publishes, creates, writes to Jira or commits keeps the arguments the
 * publisher reviewed. */
export const UNBINDABLE_TOOLS: ReadonlySet<string> = new Set([
  "github.openPR",
  "github.createRepo",
  "jira.comment",
  "jira.transition",
  "repo.commitArtifacts",
]);

export const TEXT_MAX_LENGTH = 200;
export const LONG_TEXT_MAX_LENGTH = 20_000;
const ARGUMENT_VALUE_MAX = 4_000;
const PROMPT_ARGUMENTS = "instructions_from.arguments.";

const SHAPE = /^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\])*$/;
const PART = /[A-Za-z_][A-Za-z0-9_]*|\[\d+\]/g;

const isObject = (value: unknown): value is Json =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** A prompt argument's name, which may hold `.` and `-`: the rest of the path (15.9). */
const ARGUMENT_NAME = /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/;

function parts(path: string): (string | number)[] | null {
  if (path.startsWith(PROMPT_ARGUMENTS)) {
    const name = path.slice(PROMPT_ARGUMENTS.length);
    return ARGUMENT_NAME.test(name) ? ["instructions_from", "arguments", name] : null;
  }
  if (!SHAPE.test(path)) return null;
  return (path.match(PART) ?? []).map((p) => (p.startsWith("[") ? Number(p.slice(1, -1)) : p));
}

function generic(path: (string | number)[]): string {
  let out = "";
  for (const part of path) {
    out += typeof part === "number" ? "[]" : out ? `.${part}` : part;
  }
  return out;
}

function children(node: Json): Json[] {
  const found: Json[] = [];
  for (const slot of ["steps", "branches"]) {
    const items = node[slot];
    if (Array.isArray(items)) found.push(...items.filter(isObject));
  }
  for (const slot of ["body", "default"]) {
    if (isObject(node[slot])) found.push(node[slot]);
  }
  if (Array.isArray(node.routes)) {
    for (const route of node.routes) {
      if (isObject(route) && isObject(route.then)) found.push(route.then);
    }
  }
  return found;
}

/** The node of the decoded `spec` with `nodeId`, anywhere in its tree. */
export function findNode(spec: Json, nodeId: string): Json | null {
  const stack: Json[] = isObject(spec.root) ? [spec.root] : [];
  while (stack.length > 0) {
    const node = stack.pop() as Json;
    if (node.id === nodeId) return node;
    stack.push(...children(node));
  }
  return null;
}

const MISSING = Symbol("missing");

function valueAt(root: unknown, path: (string | number)[]): unknown {
  let value = root;
  for (const part of path) {
    if (typeof part === "number") {
      if (!Array.isArray(value) || part >= value.length) return MISSING;
      value = value[part];
    } else {
      if (!isObject(value) || !(part in value)) return MISSING;
      value = value[part];
    }
  }
  return value;
}

function resolve(schema: unknown, defs: Json): Json | null {
  if (!isObject(schema)) return null;
  const ref = schema.$ref;
  if (typeof ref === "string") return resolve(defs[ref.replace("#/$defs/", "")], defs);
  return schema;
}

/** The manifest's schema at `path`, and whether the schema knows the field at all (`null` with
 * `true`: it is free-form, like a tool node's `args`). */
function schemaAt(root: Json, path: (string | number)[]): { schema: Json | null; known: boolean } {
  const defs = isObject(root.$defs) ? root.$defs : {};
  let schema: Json | null = root;
  for (const part of path) {
    schema = resolve(schema, defs);
    if (schema === null) return { schema: null, known: false };
    if (typeof part === "number") {
      if (schema.type !== "array") return { schema: null, known: false };
      schema = resolve(schema.items, defs);
    } else if (isObject(schema.properties) && part in schema.properties) {
      schema = resolve(schema.properties[part], defs);
    } else if (schema.type === "object" && !("properties" in schema)) {
      return { schema: null, known: true };
    } else {
      return { schema: null, known: false };
    }
    if (schema === null) return { schema: null, known: false };
  }
  return { schema: resolve(schema, defs), known: true };
}

function widgetAt(ui: Json, path: (string | number)[]): unknown {
  let node: unknown = ui;
  for (const part of path) {
    node = isObject(node) ? node[typeof part === "number" ? "items" : part] : undefined;
  }
  return isObject(node) ? node["ui:widget"] : undefined;
}

const int = (value: unknown): number | undefined =>
  typeof value === "number" && Number.isInteger(value) ? value : undefined;

/** The kind a JSON Schema fragment is, as `SchemaFields` draws it, or `null`. */
export function kindOfSchema(schema: Json, widget?: unknown): Kind | null {
  const options = schema.enum;
  if (Array.isArray(options) && options.every((o) => typeof o === "string")) {
    return { kind: "choice", options: options as string[] };
  }
  switch (schema.type) {
    case "string":
      return widget === "textarea"
        ? withDefined({
            kind: "long_text",
            min_length: int(schema.minLength),
            max_length: int(schema.maxLength) || LONG_TEXT_MAX_LENGTH,
          })
        : withDefined({
            kind: "text",
            min_length: int(schema.minLength),
            max_length: int(schema.maxLength) || TEXT_MAX_LENGTH,
          });
    case "integer":
      return withDefined({
        kind: "integer",
        minimum: int(schema.minimum),
        maximum: int(schema.maximum),
      });
    case "boolean":
      return { kind: "boolean" };
    case "array": {
      const items = schema.items;
      if (!isObject(items) || items.type !== "string") return null;
      if (Array.isArray(items.enum)) {
        return { kind: "choice_list", options: items.enum.map(String) };
      }
      return { kind: "text_list" };
    }
    default:
      return null;
  }
}

function withDefined(kind: Kind): Kind {
  return Object.fromEntries(
    Object.entries(kind).filter(([, v]) => v !== undefined),
  ) as unknown as Kind;
}

function kindOfValue(value: unknown): Kind | null {
  if (typeof value === "boolean") return { kind: "boolean" };
  if (typeof value === "number" && Number.isInteger(value)) return { kind: "integer" };
  if (typeof value === "string") {
    return value.length > TEXT_MAX_LENGTH || value.includes("\n")
      ? { kind: "long_text", max_length: LONG_TEXT_MAX_LENGTH }
      : { kind: "text", max_length: TEXT_MAX_LENGTH };
  }
  if (Array.isArray(value) && value.every((v) => typeof v === "string")) {
    return { kind: "text_list" };
  }
  return null;
}

/** The kind of value `target` takes in `spec`, or why it cannot be bound. `manifests` are the
 * node types (`GET /node-types`). */
export function bindableKind(
  spec: Json,
  target: Target,
  manifests: readonly NodeManifest[],
): Kind | Refusal {
  const path = parts(target.path);
  if (path === null) {
    return {
      refused: "parameter_invalid_path",
      message: `${target.path} is not a parameter path; use field names, . and [index]`,
    };
  }
  if (target.node_id === null) {
    if (path.length !== 1 || !(DOCUMENT_BINDABLE as readonly unknown[]).includes(path[0])) {
      return {
        refused: "parameter_path_not_allowed",
        message: `${target.path} of the workflow cannot be a parameter; only name and description can`,
      };
    }
    const value = valueAt(spec, path);
    if (value !== MISSING && typeof value !== "string") {
      return {
        refused: "parameter_kind_unsupported",
        message: `${target.path} does not hold text`,
      };
    }
    return path[0] === "description"
      ? { kind: "long_text", max_length: LONG_TEXT_MAX_LENGTH }
      : { kind: "text", max_length: TEXT_MAX_LENGTH };
  }
  const node = findNode(spec, target.node_id);
  if (node === null) {
    return { refused: "parameter_unknown_node", message: `there is no node ${target.node_id}` };
  }
  const type = String(node.type);
  const where = `${type} ${target.node_id}`;
  const allowed = BINDABLE[type] ?? [];
  const path_ = generic(path);
  if (type === "tool" && path_.startsWith("args.")) {
    if (UNBINDABLE_TOOLS.has(String(node.tool))) {
      return {
        refused: "parameter_path_not_allowed",
        message: `the arguments of ${String(node.tool)} cannot be parameters: it writes outside the run`,
      };
    }
  } else if (type === "agent" && path_.startsWith(PROMPT_ARGUMENTS)) {
    if (!isObject(node.instructions_from)) {
      return {
        refused: "parameter_invalid_path",
        message: `${where} takes no instructions from a team prompt`,
      };
    }
    if (path.length !== 3) {
      return {
        refused: "parameter_invalid_path",
        message: `${target.path} is not an argument`,
      };
    }
    return { kind: "long_text", max_length: ARGUMENT_VALUE_MAX };
  } else if (path_ === "instructions" && isObject(node.instructions_from)) {
    return {
      refused: "parameter_invalid_path",
      message: `${where} takes its instructions from a team prompt; bind its arguments instead`,
    };
  } else if (!allowed.includes(path_)) {
    return {
      refused: "parameter_path_not_allowed",
      message: `${target.path} of ${where} cannot be a parameter: it changes what a run may do or how it goes`,
    };
  }
  const manifest = manifests.find((m) => m.kind === type);
  const { schema, known } = manifest
    ? schemaAt(manifest.parameters as Json, path)
    : { schema: null, known: false };
  const value = valueAt(node, path);
  let kind: Kind | null;
  if (schema !== null) {
    kind = kindOfSchema(schema, widgetAt((manifest?.ui ?? {}) as Json, path));
  } else {
    if (!known) {
      return {
        refused: "parameter_invalid_path",
        message: `${target.path} is not a parameter of ${where}`,
      };
    }
    if (value === MISSING) {
      return {
        refused: "parameter_invalid_path",
        message: `${target.path} of ${where} is not set; set it in the builder first`,
      };
    }
    kind = kindOfValue(value);
  }
  return (
    kind ?? {
      refused: "parameter_kind_unsupported",
      message: `${target.path} of ${where} is not text, a number, a choice or yes/no`,
    }
  );
}

export function isRefusal(found: Kind | Refusal): found is Refusal {
  return "refused" in found;
}

/** The version's current value at `target` (`undefined` when unset). */
export function currentValue(spec: Json, target: Target): unknown {
  const path = parts(target.path);
  if (path === null) return undefined;
  const root = target.node_id === null ? spec : findNode(spec, target.node_id);
  if (root === null) return undefined;
  const value = valueAt(root, path);
  return value === MISSING ? undefined : value;
}

/** The kind a value must be to fit both: the same kind and choices, and the tighter limits;
 * `null` when they differ. */
export function mergeKinds(a: Kind, b: Kind): Kind | null {
  if (a.kind !== b.kind || JSON.stringify(a.options) !== JSON.stringify(b.options)) return null;
  const pick = (
    x: number | undefined,
    y: number | undefined,
    f: (m: number, n: number) => number,
  ) => (x === undefined ? y : y === undefined ? x : f(x, y));
  return withDefined({
    kind: a.kind,
    options: a.options,
    minimum: pick(a.minimum, b.minimum, Math.max),
    maximum: pick(a.maximum, b.maximum, Math.min),
    min_length: pick(a.min_length, b.min_length, Math.max),
    max_length: pick(a.max_length, b.max_length, Math.min),
  });
}

/** What a node of the spec offers to bind: every `(path, kind)` of its allowed fields, or the
 * refusal for a field the dialog shows disabled. For the publish dialog's field select. */
export interface BindableField {
  path: string;
  label: string;
  kind: Kind | null;
  refusal: string | null;
}

/** The fields of `nodeId` the dialog lists: each allowed path of its kind (the tool node's own
 * arguments, one per key), and the manifest's other fields, disabled with their reason. */
export function bindableFields(
  spec: Json,
  nodeId: string | null,
  manifests: readonly NodeManifest[],
  promptArguments: Record<string, readonly string[]> = {},
): BindableField[] {
  const node = nodeId === null ? spec : findNode(spec, nodeId);
  if (node === null) return [];
  let paths: string[];
  if (nodeId === null) {
    paths = [...DOCUMENT_BINDABLE];
  } else {
    const type = String(node.type);
    paths = [];
    for (const allowed of BINDABLE[type] ?? []) {
      if (allowed === PROMPT_ARGUMENTS) {
        const ref = node.instructions_from;
        if (!isObject(ref)) continue;
        const set = isObject(ref.arguments) ? Object.keys(ref.arguments) : [];
        const names = new Set([...(promptArguments[String(node.id)] ?? []), ...set]);
        paths.push(...[...names].map((n) => `${PROMPT_ARGUMENTS}${n}`));
      } else if (allowed === "args.") {
        const args = isObject(node.args) ? node.args : {};
        paths.push(...Object.keys(args).map((k) => `args.${k}`));
      } else if (allowed.includes("[]")) {
        const [head, tail] = allowed.split("[].");
        const items = node[head];
        if (Array.isArray(items)) paths.push(...items.map((_, i) => `${head}[${i}].${tail}`));
      } else {
        paths.push(allowed);
      }
    }
    const manifest = manifests.find((m) => m.kind === type);
    const props = isObject(manifest?.parameters)
      ? (manifest?.parameters as Json).properties
      : undefined;
    const heads = new Set(paths.map((p) => p.split(/[.[]/)[0]));
    const others = isObject(props)
      ? Object.keys(props).filter((k) => !heads.has(k) && k !== "rationale")
      : [];
    paths.push(...others);
  }
  return paths.map((path) => {
    const found = bindableKind(spec, { node_id: nodeId, path }, manifests);
    return isRefusal(found)
      ? { path, label: path, kind: null, refusal: found.message }
      : { path, label: path, kind: found, refusal: null };
  });
}

/** A parameter as the publish dialog holds it. */
export interface ParameterDraft {
  key: string;
  title: string;
  description?: string | null;
  required: boolean;
  targets: Target[];
}

export interface ParameterIssueFound {
  index: number;
  field: string;
  code:
    RefusalCode | "parameter_kinds_differ" | "parameter_target_twice" | "parameter_duplicate_key";
  message: string;
}

/** `check_parameters` of the engine, in the browser: the same codes in the same order, so the
 * dialog can show a refusal before the server does. */
export function checkParameters(
  spec: Json,
  parameters: readonly ParameterDraft[],
  manifests: readonly NodeManifest[],
): ParameterIssueFound[] {
  const issues: ParameterIssueFound[] = [];
  const keys = new Set<string>();
  const taken = new Set<string>();
  parameters.forEach((parameter, index) => {
    if (keys.has(parameter.key)) {
      issues.push({
        index,
        field: "key",
        code: "parameter_duplicate_key",
        message: `the key ${parameter.key} is used twice`,
      });
    }
    keys.add(parameter.key);
    let first: Kind | null = null;
    parameter.targets.forEach((target, t) => {
      const field = `targets[${t}]`;
      const place = `${target.node_id ?? ""}\u0000${target.path}`;
      if (taken.has(place)) {
        issues.push({
          index,
          field,
          code: "parameter_target_twice",
          message: `${target.path} is set by two parameters or twice by one`,
        });
        return;
      }
      taken.add(place);
      const found = bindableKind(spec, target, manifests);
      if (isRefusal(found)) {
        issues.push({ index, field, code: found.refused, message: found.message });
      } else if (first === null) {
        first = found;
      } else {
        const merged = mergeKinds(first, found);
        if (merged === null) {
          issues.push({
            index,
            field,
            code: "parameter_kinds_differ",
            message: `${target.path} takes ${found.kind}, but the first target takes ${first.kind}`,
          });
        } else {
          first = merged;
        }
      }
    });
  });
  return issues;
}

"use client";

import Form, { type IChangeEvent } from "@rjsf/core";
import type { RJSFSchema, UiSchema } from "@rjsf/utils";
import validator from "@rjsf/validator-ajv8";
import { CircleAlertIcon, SlidersHorizontalIcon, XIcon } from "lucide-react";
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";

import { JsonView } from "@/components/json-view";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { parseSchema } from "@/forms/schema-form/schema";
import { isKnownKind, KindIcon, kindLabel } from "@/runs/graph/node-kinds";
import type { NodeKind, SpecNode, WorkflowSpec } from "@/runs/graph/spec-graph";

import { useToolVersion } from "@/tools/api";
import { CUSTOM_PREFIX, manifestOf, useTeamTools, type TeamTool } from "@/tools/team-tools";

import { pinEdit, pinsOf, withPins } from "./custom-pins";
import type { ValueChange } from "./diff";
import type { Edit } from "./edits";
import type { InstructionsContext } from "./form/instructions-field";
import { formDefaults } from "./form/theme";
import type { BuilderFormContext } from "./form/workflow-ref-field";
import { ManifestIcon, type NodeManifest, type ToolManifest } from "./node-types";
import { ValueChanges } from "./history";
import { documentParams, nodeParams, paramEdit, sameParams, type Schema } from "./params";

/**
 * The builder's side panel (5.4): the selected node's parameters as a form drawn from its
 * manifest (`parameters` and `ui`), or the workflow's own fields when no node is selected. Every
 * change the form accepts becomes a `setParam` edit in the builder's buffer; a value the schema
 * refuses is shown on its field and kept out of the spec.
 */

type Json = Record<string, unknown>;

/** Applied to every manifest's `ui`: list items are removed, never copied or reordered. */
export const GLOBAL_UI = { "ui:globalOptions": { orderable: false, copyable: false } };

/** The instructions as the step's form draws them (15.9): an agent's `instructions_from` field
 * draws the written text too, and a reviewer is offered no team prompt or resources unless it
 * has them already. */
function stepForm(schema: Schema, ui: UiSchema, values: Json): { schema: Schema; ui: UiSchema } {
  if (ui.instructions_from?.["ui:field"] !== "instructions_from") return { schema, ui };
  let properties = schema.properties as Json;
  if (values.review && !values.resources) {
    properties = Object.fromEntries(
      Object.entries(properties).filter(([name]) => name !== "resources"),
    );
  }
  return {
    schema: { ...schema, properties },
    ui: { ...ui, instructions: { "ui:widget": "hidden" } },
  };
}

/**
 * A form over `values`, which are the spec's: each accepted change goes to `onChange` as the
 * whole new value. A change from outside (undo, Discard, a rebase) starts the form again from it.
 * Also the step's form when a run is rerun from it (12.4).
 */
export function ParamForm({
  idPrefix,
  schema,
  ui,
  values,
  readOnly = false,
  context,
  tools,
  extraContext,
  onChange,
}: {
  idPrefix: string;
  schema: Schema;
  ui: UiSchema;
  values: Json;
  /** An older version (5.7): shown, not edited. */
  readOnly?: boolean;
  /** Where the form is, for fields that look things up (a subflow's workflow, 6.5). */
  context?: BuilderFormContext;
  /** The tools the node may be granted, with their legs (13.9): the manifest's `tools`. */
  tools?: ToolManifest[];
  /** More for the form's fields (the team tools' reasons and argument fields, 15.7). */
  extraContext?: Record<string, unknown>;
  onChange: (next: Json) => void;
}) {
  const [draft, setDraft] = useState(values);
  const [seen, setSeen] = useState(values);
  const [epoch, setEpoch] = useState(0);
  if (!sameParams(values, seen)) {
    setSeen(values);
    if (!sameParams(values, draft)) {
      setDraft(values);
      setEpoch((e) => e + 1);
    }
  }

  // Two values changed at once (15.9's instructions switch) are one change, outside rjsf. The
  // callback never changes, as rjsf does not draw a field again for a new function.
  const latest = useRef({ draft, values, onChange });
  useLayoutEffect(() => {
    latest.current = { draft, values, onChange };
  });
  const setValues = useCallback((patch: Json) => {
    const patched = (base: Json) =>
      Object.fromEntries(Object.entries({ ...base, ...patch }).filter(([, v]) => v !== undefined));
    const next = patched(latest.current.draft);
    latest.current.draft = next;
    setDraft(next);
    // Over the accepted values, so a field the form holds as invalid is not sent with them.
    const accepted = patched(latest.current.values);
    latest.current.values = accepted;
    latest.current.onChange(accepted);
  }, []);
  const instructions: InstructionsContext = {
    instructions: draft.instructions as string | undefined,
    ref: (draft.instructions_from ?? undefined) as InstructionsContext["ref"],
    offerPrompt: !draft.review,
    set: setValues,
  };
  const form = stepForm(schema, ui, draft);

  return (
    <Form
      key={epoch}
      {...formDefaults}
      idPrefix={idPrefix}
      schema={form.schema as RJSFSchema}
      uiSchema={{ ...GLOBAL_UI, ...form.ui }}
      formData={draft}
      readonly={readOnly}
      formContext={{ ...context, tools, instructions, ...extraContext }}
      validator={validator}
      className="flex flex-col gap-4"
      onChange={(event: IChangeEvent<Json>) => {
        const next = event.formData ?? {};
        setDraft(next);
        if (event.errors.length === 0) onChange(next);
      }}
    />
  );
}

function PanelHeader({
  icon,
  title,
  aside,
  description,
  onClose,
}: {
  icon: React.ReactNode;
  title: string;
  aside?: React.ReactNode;
  description?: string;
  onClose?: () => void;
}) {
  return (
    <div className="flex items-start gap-2 border-b bg-surface-subtle px-4 py-3">
      <span className="mt-1 shrink-0 text-muted-foreground">{icon}</span>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <h2 className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-section font-semibold">
          {title}
          {aside}
        </h2>
        {description ? <p className="text-caption text-muted-foreground">{description}</p> : null}
      </div>
      {onClose ? (
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Close" onClick={onClose}>
          <XIcon aria-hidden="true" />
        </Button>
      ) : null}
    </div>
  );
}

/** The team tools (`custom.<id>`) a node names, as ids. */
function namedBy(node: SpecNode): string[] {
  const names: string[] =
    node.type === "agent" ? (node.tools ?? []) : node.type === "tool" ? [node.tool] : [];
  return names.filter((n) => n.startsWith(CUSTOM_PREFIX)).map((n) => n.slice(CUSTOM_PREFIX.length));
}

const WRITES_REASON =
  "Writes outside the run. Use it as a tool node after a gate: an agent cannot be granted it.";

/** What the form offers beside the platform's tools (15.7): the team's published tools (and any
 * the node names already), their legs, and for an agent the reason a tool that writes is off. */
function teamToolChoices(node: SpecNode, manifest: NodeManifest | undefined, team: TeamTool[]) {
  const kind = node.type;
  const offers = kind === "agent" || kind === "tool";
  const names = offers
    ? [
        ...new Set([
          ...team.map((t) => t.name),
          ...namedBy(node).map((id) => `${CUSTOM_PREFIX}${id}`),
        ]),
      ]
    : [];
  const known = new Set((manifest?.tools ?? []).map((t) => t.name));
  const extra = offers ? team.filter((t) => !known.has(t.name)).map(manifestOf) : [];
  const disabled: Record<string, string> =
    kind === "agent"
      ? Object.fromEntries(team.filter((t) => t.writes).map((t) => [t.name, WRITES_REASON]))
      : {};
  return { names, manifests: [...(manifest?.tools ?? []), ...extra], disabled };
}

/** The manifest's schema with the team's tools among the choices of the agent's `tools` or the
 * tool node's `tool`. */
function withTeamChoices(schema: Schema, kind: string, names: string[]): Schema {
  if (names.length === 0) return schema;
  const properties = schema.properties as Record<string, Schema> | undefined;
  const add = (list: unknown) => [
    ...(Array.isArray(list) ? list : []),
    ...names.filter((n) => !(Array.isArray(list) && list.includes(n))),
  ];
  if (kind === "agent" && properties?.tools) {
    const tools = properties.tools;
    const items = (tools.items ?? {}) as Schema;
    return {
      ...schema,
      properties: {
        ...properties,
        tools: { ...tools, items: { ...items, enum: add(items.enum) } },
      },
    };
  }
  if (kind === "tool" && properties?.tool) {
    return {
      ...schema,
      properties: { ...properties, tool: { ...properties.tool, enum: add(properties.tool.enum) } },
    };
  }
  return schema;
}

/** What changed in a node or the workflow since the version compared with (5.7). */
function ChangedSince({
  changes,
  compared,
}: {
  changes: ValueChange[];
  compared: number | "proposal";
}) {
  const title =
    compared === "proposal" ? "Changed by the proposal" : `Changed since version ${compared}`;
  return (
    <section
      aria-label={title}
      data-testid="panel-changes"
      className="flex flex-col gap-2 rounded-md border bg-surface-subtle p-3"
    >
      <h3 className="text-caption font-medium text-muted-foreground">{title}</h3>
      <ValueChanges changes={changes} />
    </section>
  );
}

/** The values that changed since the version compared with, and its number (`proposal`: what
 * the Architect's proposal would change, 9.5). */
export interface PanelChanges {
  changes: ValueChange[];
  compared: number | "proposal";
}

/** The selected node's parameters. */
export function NodePanel({
  node,
  manifests,
  pending,
  error,
  retry,
  refusal,
  issues = [],
  changes = null,
  readOnly = false,
  context,
  spec,
  onEdit,
  onClose,
}: {
  node: SpecNode;
  manifests: NodeManifest[];
  pending: boolean;
  error: string | null;
  retry: () => void;
  /** A refusal (a `422`, an op error) that names this node. */
  refusal: string | null;
  /** What keeps this node from running, as the live check found it (5.6). */
  issues?: string[];
  changes?: PanelChanges | null;
  readOnly?: boolean;
  /** The workspace and the workflow being edited, for a subflow's workflow picker (6.5). */
  context?: BuilderFormContext;
  /** The workflow being edited: a team tool picked here is pinned in it (15.7). */
  spec?: WorkflowSpec;
  onEdit: (edit: Edit) => void;
  onClose?: () => void;
}) {
  const manifest = manifests.find((m) => m.kind === node.type);
  const known = isKnownKind(node.type);
  const label = manifest?.label ?? (known ? kindLabel(node.type as NodeKind) : node.type);
  const icon = known ? (
    <KindIcon kind={node.type as NodeKind} className="size-4" />
  ) : (
    <ManifestIcon name={manifest?.icon ?? ""} className="size-4" />
  );
  const values = nodeParams(node, manifest);
  const team = useTeamTools(context?.workspaceId);
  const teamTools = useMemo(() => teamToolChoices(node, manifest, team), [node, manifest, team]);
  const named = namedBy(node);
  // The pinned version of the team tool a tool node calls draws its arguments (15.7).
  const calledId = node.type === "tool" && named[0] ? named[0] : null;
  const pinnedVersion =
    calledId && spec ? (pinsOf(spec).find((p) => p.id === calledId)?.version ?? null) : null;
  const pinnedTool = useToolVersion(
    context?.workspaceId ?? "",
    calledId ?? "",
    context?.workspaceId ? pinnedVersion : null,
  );
  const argFields = useMemo(() => {
    const parsed = pinnedTool.data
      ? parseSchema(pinnedTool.data.input_schema, {
          tool: true,
          about: pinnedTool.data.description,
        })
      : null;
    return parsed && "fields" in parsed ? parsed.fields : undefined;
  }, [pinnedTool.data]);
  const published = useMemo(() => new Map(team.map((t) => [t.id, t.version])), [team]);

  let body: React.ReactNode;
  if (pending) body = <LoadingState label="Loading node types…" />;
  else if (error) body = <ErrorState message={error} onRetry={retry} />;
  else if (!manifest) {
    body = (
      <div className="flex flex-col gap-3">
        <EmptyState icon={SlidersHorizontalIcon} message="No editable parameters for this kind." />
        <JsonView value={node} />
      </div>
    );
  } else {
    const schema = withTeamChoices(manifest.parameters as Schema, node.type, teamTools.names);
    const ui = { ...(manifest.ui ?? {}) } as UiSchema;
    if (calledId && argFields) ui.args = { "ui:field": "tool_args" };
    body = (
      <ParamForm
        key={node.id}
        idPrefix={`param-${node.id}`}
        schema={schema}
        ui={ui}
        values={values}
        readOnly={readOnly}
        context={context}
        tools={teamTools.manifests}
        extraContext={{
          skillPicker:
            node.type === "agent" && context?.workspaceId
              ? {
                  workspaceId: context.workspaceId,
                  nodeTools: node.tools ?? [],
                  grant: readOnly
                    ? undefined
                    : (tools: string[]) =>
                        // Its own edit, with no key, so one undo takes back just the grant.
                        onEdit({
                          label: `Grant ${tools.join(", ")} to ${node.id}`,
                          ops: [
                            {
                              op: "setParam",
                              node_id: node.id,
                              path: "tools",
                              value: [...(node.tools ?? []), ...tools],
                            },
                          ],
                        }),
                }
              : undefined,
          disabledTools: teamTools.disabled,
          argFields,
          argKey: `${calledId}@${pinnedVersion}`,
        }}
        onChange={(next) => {
          const edit = paramEdit(node.id, values, next, schema);
          if (!edit) return;
          // Another tool takes none of the last one's arguments.
          const swapped = node.type === "tool" && next.tool !== values.tool;
          const cleared =
            swapped && !edit.ops.some((op) => op.op === "setParam" && op.path.startsWith("args"));
          const full: Edit = cleared
            ? {
                ...edit,
                ops: [...edit.ops, { op: "setParam", node_id: node.id, path: "args", value: null }],
              }
            : edit;
          // Switching where the instructions come from is an undo step of its own.
          const paths = full.ops.map((op) => (op.op === "setParam" ? op.path : ""));
          if (paths.includes("instructions") && paths.some((p) => p === "instructions_from")) {
            delete full.key;
          }
          onEdit(spec ? withPins(spec, full, published) : full);
        }}
      />
    );
  }

  return (
    <div className="flex min-h-0 flex-col" data-testid="node-panel" data-node={node.id}>
      <PanelHeader
        icon={icon}
        title={label}
        aside={
          <span className="min-w-0 font-mono text-caption font-normal break-all text-foreground-secondary">
            {node.id}
          </span>
        }
        description={manifest?.description}
        onClose={onClose}
      />
      <div className="@container flex flex-col gap-4 overflow-y-auto p-4">
        {refusal ? (
          <p role="alert" className="flex items-start gap-1 text-meta text-status-failed">
            <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span>{refusal}</span>
          </p>
        ) : null}
        {issues.length > 0 ? (
          <ul aria-label="Issues" className="flex flex-col gap-1">
            {issues.map((issue) => (
              <li key={issue} className="flex items-start gap-1 text-meta text-status-failed">
                <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                <span>{issue}</span>
              </li>
            ))}
          </ul>
        ) : null}
        {changes && changes.changes.length > 0 ? <ChangedSince {...changes} /> : null}
        {spec && !readOnly
          ? named.map((id) => {
              const pin = pinsOf(spec).find((p) => p.id === id);
              const latest = team.find((t) => t.id === id)?.version;
              if (!pin || latest === undefined || latest <= pin.version) return null;
              return (
                <div
                  key={id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-surface-subtle p-3"
                >
                  <p className="min-w-0 text-meta text-foreground-secondary">
                    <span className="font-mono">{`${CUSTOM_PREFIX}${id}`}</span>{" "}
                    {`v${pin.version} pinned · v${latest} available`}
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => onEdit(pinEdit(id, latest, spec))}
                  >
                    {`Use v${latest}`}
                  </Button>
                </div>
              );
            })
          : null}
        {body}
      </div>
    </div>
  );
}

/** The workflow's own fields; `providers` are the agent manifest's `provider` choices (8.3), so
 * the panel keeps no list of its own. */
function documentSchema(providers: string[]): Schema {
  if (providers.length === 0) return DOCUMENT_SCHEMA;
  const properties = DOCUMENT_SCHEMA.properties as Record<string, unknown>;
  return {
    ...DOCUMENT_SCHEMA,
    properties: {
      ...properties,
      provider: {
        type: "string",
        enum: providers,
        title: "Provider",
        description:
          "Where every step that names no provider runs. Unset: the workspace's default provider. " +
          "A run can choose its own when it starts; a step that names a provider keeps it.",
      },
    },
  };
}

const DOCUMENT_SCHEMA: Schema = {
  type: "object",
  required: ["name"],
  properties: {
    name: { type: "string", minLength: 1, title: "Name" },
    description: { type: "string", title: "Description" },
    budget_usd: {
      type: "number",
      minimum: 0.01,
      maximum: 1_000_000,
      title: "Budget",
      description:
        "What a run of this workflow may spend, a hard stop once reached. A run can set its own. " +
        "Unset: the workspace's default budget, or none.",
    },
    input: {
      type: "object",
      title: "Run input",
      description:
        "What a person starting a run is asked for: the first step works on it. Without a label, " +
        "the input is optional and unnamed.",
      required: ["label"],
      properties: {
        label: {
          type: "string",
          minLength: 1,
          maxLength: 80,
          title: "Label",
          description: 'The question the run sheet asks, e.g. "What should the team change?".',
        },
        required: {
          type: "boolean",
          title: "Required",
          description: "A run cannot start without it.",
        },
        description: { type: "string", maxLength: 300, title: "Help" },
        example: { type: "string", maxLength: 300, title: "Example" },
      },
    },
    input_schema: {
      type: "object",
      title: "Input schema",
      description:
        "A JSON Schema the input must match (6.6). A workflow that calls this one checks what it " +
        "gives it, and the step before the call must declare what it requires.",
    },
    run_record: {
      type: "object",
      title: "Run record",
      description:
        "Whether a run of this workflow writes a record of itself into the repo, over the " +
        "workspace's setting (Settings › Integrations). An approver still decides each push.",
      properties: {
        enabled: {
          type: "boolean",
          title: "Write a run record",
          oneOf: [
            { const: true, title: "On" },
            { const: false, title: "Off" },
          ],
        },
        include_prompts: {
          type: "boolean",
          title: "Include prompts",
          description: "Prompts in a public repo can be read by anyone.",
          oneOf: [
            { const: true, title: "On" },
            { const: false, title: "Off" },
          ],
        },
      },
    },
    repo_rules: {
      type: "object",
      title: "Repo rule files",
      description:
        "Tell every agent this repository's AGENTS.md, CLAUDE.md or Copilot instructions as its " +
        "conventions. Turn off to ignore them; the workspace rules still apply.",
      properties: {
        load: { type: "boolean", title: "Load repo rule files" },
      },
    },
    output_schema: {
      type: "object",
      title: "Output schema",
      description:
        "A JSON Schema the workflow's output must match (6.6). A workflow that calls this one " +
        "reads the call's output as typed.",
    },
  },
};

const DOCUMENT_UI: UiSchema = {
  description: { "ui:widget": "textarea", "ui:options": { rows: 3 } },
  budget_usd: { "ui:widget": "usd", "ui:placeholder": "No budget" },
  provider: { "ui:placeholder": "Workspace default" },
  input: {
    "ui:order": ["label", "required", "description", "example"],
    description: { "ui:widget": "textarea", "ui:options": { rows: 2 } },
    example: { "ui:widget": "textarea", "ui:options": { rows: 2 } },
  },
  run_record: {
    "ui:order": ["enabled", "include_prompts"],
    enabled: { "ui:widget": "select", "ui:placeholder": "Workspace default" },
    include_prompts: { "ui:widget": "select", "ui:placeholder": "Workspace default" },
  },
  repo_rules: { load: { "ui:widget": "switch" } },
  input_schema: { "ui:field": "json", "ui:options": { advanced: true } },
  output_schema: { "ui:field": "json", "ui:options": { advanced: true } },
};

/** The workflow's own fields: name, description, budget, run input and, as a composite's
 * typed ports (6.6), its input and output schemas. */
export function WorkflowPanel({
  spec,
  changes = null,
  readOnly = false,
  providers = [],
  onEdit,
  onClose,
}: {
  spec: WorkflowSpec;
  changes?: PanelChanges | null;
  readOnly?: boolean;
  /** The providers an agent may run on, from the agent manifest (8.3). */
  providers?: string[];
  onEdit: (edit: Edit) => void;
  onClose?: () => void;
}) {
  const values = documentParams(spec);
  const schema = documentSchema(providers);
  return (
    <div className="flex min-h-0 flex-col" data-testid="workflow-panel">
      <PanelHeader
        icon={<SlidersHorizontalIcon aria-hidden="true" className="size-4" />}
        title="Workflow"
        description={
          readOnly
            ? "Select a step to see its parameters."
            : "Select a step to edit its parameters."
        }
        onClose={onClose}
      />
      <div className="@container flex flex-col gap-4 overflow-y-auto p-4">
        {changes && changes.changes.length > 0 ? <ChangedSince {...changes} /> : null}
        <ParamForm
          idPrefix="workflow"
          schema={schema}
          ui={DOCUMENT_UI}
          values={values}
          readOnly={readOnly}
          onChange={(next) => {
            const edit = paramEdit(null, values, next, schema);
            if (edit) onEdit(edit);
          }}
        />
      </div>
    </div>
  );
}

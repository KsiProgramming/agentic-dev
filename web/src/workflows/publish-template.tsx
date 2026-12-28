"use client";

import {
  CircleAlertIcon,
  InfoIcon,
  LoaderCircleIcon,
  PlusIcon,
  Trash2Icon,
  XIcon,
} from "lucide-react";
import {
  useCallback,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type RefObject,
} from "react";
import { toast } from "sonner";

import { JsonView } from "@/components/json-view";
import { ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import type { DraftedTemplate } from "@/definitions/api";
import { useDefinitions } from "@/definitions/api";
import { FillFromFile } from "@/definitions/fill-template";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";
import type { Requirement } from "@/api/queries";
import { REQUIREMENT_LABEL, workflowRequires } from "@/runs/new-run/readiness";
import { allSpecNodes, type WorkflowSpec } from "@/runs/graph/spec-graph";
import {
  BINDABLE,
  bindableFields,
  checkParameters,
  currentValue,
  mergeKinds,
  type BindableField,
  type Kind,
  type KindName,
  type ParameterDraft,
} from "@/templates/parameters";
import { TEMPLATE_ICON_CHOICES } from "@/templates/icons";
import { cn } from "@/lib/utils";

import {
  cannotPublishIssues,
  parameterIssuesOf,
  usePublishTemplate,
  useWorkflowTemplate,
  type ParameterIssue,
  type PublishedTemplate,
  type TemplateIconName,
} from "./api";
import { GateResult, useGateChoice } from "./gate-result";
import type { NodeManifest } from "./node-types";
import { usePromptArguments } from "./prompt-arguments";

/**
 * Publish a workflow version as a template (15.2): its name, description and icon in the
 * gallery, and the parameters a person fills in when they start it, each bound to fields of the
 * version's spec. A side sheet from 768 px, a full-height bottom sheet below. Everything a
 * person or an agent wrote (names, instructions, values) is shown as text.
 */

export const NAME_MAX = 80;
export const DESCRIPTION_MAX = 500;
export const PARAMETER_HELP_MAX = 300;
export const MAX_PARAMETERS = 20;
export const MAX_TARGETS = 8;
export const KEY_PATTERN = /^[a-z][a-z0-9_]{0,39}$/;

/** What a field takes, as the run sheet draws it. */
export const KIND_LABEL: Record<KindName, string> = {
  text: "Text",
  long_text: "Long text",
  text_list: "List of text",
  choice: "One choice",
  choice_list: "List of choices",
  integer: "Whole number",
  boolean: "Yes or no",
};

/** The target's step select value for the document's own fields. */
const WORKFLOW = "@workflow";

/** A parameter key from its title: lower case letters, digits and `_`, starting with a letter. */
export function keyFromTitle(title: string): string {
  const ascii = title.normalize("NFKD").replace(/[^\p{ASCII}]/gu, "");
  return ascii
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+/, "")
    .slice(0, 40)
    .replace(/_+$/, "");
}

interface TargetDraft {
  /** A node id, `WORKFLOW` or "" while none is chosen. */
  node: string;
  path: string;
}

interface ParamState {
  uid: number;
  title: string;
  key: string;
  /** The key was typed by hand: it no longer follows the title. */
  keyEdited: boolean;
  help: string;
  required: boolean;
  targets: TargetDraft[];
}

const isComplete = (t: TargetDraft) => t.node !== "" && t.path !== "";
const asTarget = (t: TargetDraft) => ({
  node_id: t.node === WORKFLOW ? null : t.node,
  path: t.path,
});

type Json = Record<string, unknown>;

/** Where an issue shows: "<parameter index>:<field>" to its messages. */
type Placed = Map<string, string[]>;

function place(into: Placed, index: number, field: string, message: string) {
  const key = `${index}:${field}`;
  const found = into.get(key) ?? [];
  if (!found.includes(message)) found.push(message);
  into.set(key, found);
}

export interface PublishTemplateSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  workflowId: string;
  /** The version to offer, which is the one shown in the builder. */
  version: number;
  spec: WorkflowSpec;
  manifests: NodeManifest[];
}

export function PublishTemplateSheet({ open, onOpenChange, ...props }: PublishTemplateSheetProps) {
  const wide = useMediaQuery(MD_UP);
  // The draft made from a file (15.5). The one asked for here is kept while the builder is open,
  // so that closing the sheet does not lose it; after a reload it is found in the list. It
  // belongs to one version. An id of null means it was dismissed or published.
  const [filled, setFilled] = useState<{ version: number; id: string | null } | null>(null);
  const asked = filled?.version === props.version ? filled : null;
  const earlier = useDefinitions(props.workspaceId, "template", 50, undefined, open);
  const found = earlier.data?.find(
    (d) =>
      d.workflow?.id === props.workflowId &&
      d.workflow.version === props.version &&
      d.saved === 0 &&
      d.status !== "failed" &&
      d.status !== "nothing_found",
  );
  const draftId = asked ? asked.id : (found?.id ?? null);
  // The draft already put into the fields, so that opening the sheet again does not do it again.
  const handledRef = useRef<string | null>(null);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        size="md"
        className="gap-0 data-[side=bottom]:h-svh"
        data-testid="publish-template-sheet"
      >
        {/* Mounted only while open, so a closed sheet asks for nothing and a new opening starts
            from the live template. */}
        <SheetBody
          {...props}
          draftId={draftId}
          autoFill={asked !== null && asked.id !== null}
          handledRef={handledRef}
          onDraftId={(id) => setFilled({ version: props.version, id })}
          onOpenChange={onOpenChange}
        />
      </SheetContent>
    </Sheet>
  );
}

function SheetBody({
  onOpenChange,
  ...props
}: Omit<PublishTemplateSheetProps, "open"> & {
  onOpenChange: (open: boolean) => void;
  draftId: string | null;
  autoFill: boolean;
  handledRef: RefObject<string | null>;
  onDraftId: (id: string | null) => void;
}) {
  const { workspaceId, workflowId, version } = props;
  const template = useWorkflowTemplate(workspaceId, workflowId, version);
  return (
    <>
      <SheetHeader className="border-b">
        <SheetTitle>Publish as template</SheetTitle>
        <SheetDescription>
          Version {version} appears in your workspace&apos;s gallery for teammates to start.
        </SheetDescription>
      </SheetHeader>
      {template.isError ? (
        <div className="p-4">
          <ErrorState message={template.error.message} onRetry={() => void template.refetch()} />
        </div>
      ) : !template.data ? (
        <div className="p-4">
          <LoadingState rows={5} label="Loading the template…" />
        </div>
      ) : (
        <PublishForm
          {...props}
          live={template.data.live}
          evidence={template.data.evidence ?? null}
          onOpenChange={onOpenChange}
        />
      )}
    </>
  );
}

/** A parameter without its row id, to tell whether a person changed it. */
const valuesOf = (p: ParamState) => [p.title, p.key, p.help, p.required, p.targets];

function initialParams(live: PublishedTemplate | null): ParamState[] {
  return (live?.parameters ?? []).map((p, i) => ({
    uid: i,
    title: p.title,
    key: p.key,
    keyEdited: true,
    help: p.description ?? "",
    required: p.required,
    targets: p.targets.map((t) => ({ node: t.node_id ?? WORKFLOW, path: t.path })),
  }));
}

function PublishForm({
  workspaceId,
  workflowId,
  version,
  spec,
  manifests,
  live,
  evidence,
  draftId,
  autoFill,
  handledRef,
  onDraftId,
  onOpenChange,
}: Omit<PublishTemplateSheetProps, "open"> & {
  autoFill: boolean;
  handledRef: RefObject<string | null>;
  draftId: string | null;
  onDraftId: (id: string | null) => void;
  live: PublishedTemplate | null;
  evidence: { runs: number; completed: number } | null;
  onOpenChange: (open: boolean) => void;
}) {
  const nameId = useId();
  const descriptionId = useId();
  const publish = usePublishTemplate(workspaceId, workflowId);
  const choice = useGateChoice({
    workspaceId,
    workflowId,
    version,
    target: "template",
    enabled: true,
  });
  const [name, setName] = useState(live?.name ?? spec.name);
  const [description, setDescription] = useState(live?.description ?? spec.description ?? "");
  const [icon, setIcon] = useState<string>(live?.icon ?? "workflow");
  const [params, setParams] = useState<ParamState[]>(() => initialParams(live));
  const [nextUid, setNextUid] = useState(params.length);
  // The server's issues belong to the parameters it checked: a change drops them.
  const [refused, setRefused] = useState<{ params: ParamState[]; issues: ParameterIssue[] } | null>(
    null,
  );

  // The draft whose details are in the fields: publishing marks it saved (15.5).
  const [fromDraft, setFromDraft] = useState<string | null>(null);
  // What the fields held before anyone touched them; a fill replaces it, so a second fill over an
  // untouched first one does not ask.
  const [untouched, setUntouched] = useState(() =>
    JSON.stringify([name, description, icon, params.map(valuesOf)]),
  );
  const typed = JSON.stringify([name, description, icon, params.map(valuesOf)]) !== untouched;

  const fill = useCallback(
    (drafted: DraftedTemplate, id: string) => {
      const next: ParamState[] = (drafted.parameters ?? []).map((p, i) => ({
        uid: nextUid + i,
        title: p.title,
        key: p.key,
        keyEdited: true,
        help: p.description ?? "",
        required: p.required ?? false,
        targets: p.targets.map((t) => ({ node: t.node_id ?? WORKFLOW, path: t.path })),
      }));
      const filledName = drafted.name.slice(0, NAME_MAX);
      const filledDescription = (drafted.description ?? "").slice(0, DESCRIPTION_MAX);
      setName(filledName);
      setDescription(filledDescription);
      setIcon(drafted.icon);
      setParams(next);
      setNextUid(nextUid + next.length);
      setUntouched(
        JSON.stringify([filledName, filledDescription, drafted.icon, next.map(valuesOf)]),
      );
      setFromDraft(id);
    },
    [nextUid],
  );

  const promptArguments = usePromptArguments(workspaceId, spec);
  const requires = useMemo(() => workflowRequires(spec), [spec]);
  const specJson = spec as unknown as Json;
  const steps = useMemo(() => allSpecNodes(spec).filter((n) => n.type in BINDABLE), [spec]);

  // The checks the server makes, here first. Only complete targets are checked; their index in
  // the check maps back to the row.
  const placed = useMemo(() => {
    const found: Placed = new Map();
    const drafts: ParameterDraft[] = params.map((p) => ({
      key: p.key,
      title: p.title,
      required: p.required,
      targets: p.targets.filter(isComplete).map(asTarget),
    }));
    const rows = params.map((p) =>
      p.targets
        .map((t, i) => [t, i] as const)
        .filter(([t]) => isComplete(t))
        .map(([, i]) => i),
    );
    for (const issue of checkParameters(specJson, drafts, manifests)) {
      const at = /^targets\[(\d+)\]$/.exec(issue.field);
      const field = at ? `targets[${rows[issue.index][Number(at[1])]}]` : issue.field;
      place(found, issue.index, field, issue.message);
    }
    if (refused && refused.params === params) {
      for (const issue of refused.issues) place(found, issue.index, issue.field, issue.message);
    }
    return found;
  }, [params, refused, specJson, manifests]);

  const keyInvalid = (p: ParamState) => p.key !== "" && !KEY_PATTERN.test(p.key);
  const incomplete =
    name.trim() === "" ||
    params.some(
      (p) =>
        p.title.trim() === "" ||
        !KEY_PATTERN.test(p.key) ||
        p.targets.length === 0 ||
        !p.targets.every(isComplete),
    );
  const valid = !incomplete && placed.size === 0;

  function change(next: ParamState[]) {
    setParams(next);
  }
  function patch(uid: number, fields: Partial<ParamState>) {
    change(params.map((p) => (p.uid === uid ? { ...p, ...fields } : p)));
  }
  function addParameter() {
    change([
      ...params,
      {
        uid: nextUid,
        title: "",
        key: "",
        keyEdited: false,
        help: "",
        required: false,
        targets: [{ node: "", path: "" }],
      },
    ]);
    setNextUid(nextUid + 1);
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!valid || publish.isPending || choice.blocked) return;
    const sent = params;
    try {
      const out = await publish.mutateAsync({
        version,
        name: name.trim(),
        description: description.trim(),
        icon: icon as TemplateIconName,
        parameters: sent.map((p) => ({
          key: p.key,
          title: p.title.trim(),
          description: p.help.trim() || null,
          required: p.required,
          targets: p.targets.map(asTarget),
        })),
        from_draft: fromDraft ? { draft_id: fromDraft, item: "template" } : undefined,
        override: choice.override,
      });
      // Its details are published now, or were not wanted: a later opening starts clean.
      if (draftId) onDraftId(null);
      toast.success(`Published ${out.name} as template version ${out.template_version}`);
      onOpenChange(false);
    } catch (err) {
      const issues = parameterIssuesOf(err);
      if (issues.length > 0) setRefused({ params: sent, issues });
    }
  }

  const failure = publish.error;
  const workflowIssues = cannotPublishIssues(failure);
  // A refusal of parameters shows on them, not here.
  const showFailure = failure && parameterIssuesOf(failure).length === 0;

  return (
    <form onSubmit={onSubmit} noValidate className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
        {live ? (
          <p className="text-meta text-foreground-secondary" data-testid="replaces">
            Publishing replaces template version {live.template_version}.
          </p>
        ) : null}
        <Evidence version={version} evidence={evidence} />
        <FillFromFile
          workspaceId={workspaceId}
          workflowId={workflowId}
          version={version}
          draftId={draftId}
          autoFill={autoFill}
          handledRef={handledRef}
          onDraftId={onDraftId}
          typed={typed}
          onFill={fill}
        />
        <Field>
          <FieldLabel htmlFor={nameId}>Name</FieldLabel>
          <Input
            id={nameId}
            value={name}
            maxLength={NAME_MAX}
            autoComplete="off"
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor={descriptionId}>Description</FieldLabel>
          <Textarea
            id={descriptionId}
            rows={3}
            value={description}
            maxLength={DESCRIPTION_MAX}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
        <IconPicker value={icon} onChange={setIcon} />
        {requires.length > 0 ? <Requires requires={requires} /> : null}
        <section aria-labelledby={`${nameId}-parameters`} className="flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <h3
              id={`${nameId}-parameters`}
              className="text-caption font-medium text-muted-foreground"
            >
              Parameters
            </h3>
            <p className="text-meta text-foreground-secondary">
              What a person fills in when they start it. Each one sets fields of this version.
            </p>
          </div>
          {params.map((p, index) => (
            <ParameterBlock
              key={p.uid}
              index={index}
              param={p}
              spec={specJson}
              manifests={manifests}
              promptArguments={promptArguments}
              steps={steps}
              placed={placed}
              keyInvalid={keyInvalid(p)}
              onChange={(fields) => patch(p.uid, fields)}
              onRemove={() => change(params.filter((x) => x.uid !== p.uid))}
            />
          ))}
          <div>
            <Button
              type="button"
              variant="outline"
              disabled={params.length >= MAX_PARAMETERS}
              onClick={addParameter}
            >
              <PlusIcon aria-hidden="true" data-icon="inline-start" />
              Add parameter
            </Button>
          </div>
        </section>
        <GateResult choice={choice} />
        {showFailure ? (
          <Alert variant="destructive">
            <CircleAlertIcon aria-hidden="true" />
            <AlertTitle>{failure.message}</AlertTitle>
            {workflowIssues.length > 0 ? (
              <AlertDescription>
                <ul className="flex flex-col gap-1">
                  {workflowIssues.map((issue, i) => (
                    <li key={i}>{issue.message}</li>
                  ))}
                </ul>
              </AlertDescription>
            ) : null}
          </Alert>
        ) : null}
      </div>
      <SheetFooter className="flex-row items-center justify-end gap-2 border-t">
        {incomplete ? (
          <p className="mr-auto text-meta text-foreground-secondary">
            Complete the name and every parameter to publish.
          </p>
        ) : null}
        <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button type="submit" disabled={!valid || publish.isPending || choice.blocked}>
          {publish.isPending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="animate-spin"
            />
          ) : null}
          {publish.isPending
            ? "Publishing…"
            : choice.overriding
              ? "Publish anyway"
              : "Publish template"}
        </Button>
      </SheetFooter>
    </form>
  );
}

/** How much the version has been run, or that it has not completed yet. Never blocks. */
function Evidence({
  version,
  evidence,
}: {
  version: number;
  evidence: { runs: number; completed: number } | null;
}) {
  if (!evidence || evidence.completed === 0) {
    return (
      <Alert data-testid="evidence-warning" role="status">
        <InfoIcon aria-hidden="true" />
        <AlertDescription>
          No run of version {version} has completed yet. Run it once before teammates do.
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <p className="text-meta text-foreground-secondary" data-testid="evidence">
      Version {version}: {evidence.runs} {evidence.runs === 1 ? "run" : "runs"},{" "}
      {evidence.completed} completed
    </p>
  );
}

function Requires({ requires }: { requires: Requirement[] }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5" data-testid="requires">
      <span className="text-caption font-medium text-muted-foreground">Requires</span>
      {requires.map((r) => (
        <Badge key={r} variant="outline" className="text-foreground">
          {REQUIREMENT_LABEL[r]}
        </Badge>
      ))}
    </div>
  );
}

/** The icon of the template's card: one of a fixed set. Real radio inputs, so the arrow keys
 * move through them. */
function IconPicker({ value, onChange }: { value: string; onChange: (name: string) => void }) {
  const group = useId();
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-2 text-body font-medium text-foreground">Icon</legend>
      <div className="grid grid-cols-6 gap-2">
        {TEMPLATE_ICON_CHOICES.map(({ name, label, icon: Icon }) => (
          <label
            key={name}
            title={label}
            className={cn(
              "flex h-10 cursor-pointer items-center justify-center rounded-md border border-border text-muted-foreground hover:bg-surface-subtle",
              "has-[:checked]:border-primary has-[:checked]:bg-surface-subtle has-[:checked]:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
            )}
          >
            <input
              type="radio"
              name={group}
              value={name}
              checked={value === name}
              aria-label={label}
              onChange={() => onChange(name)}
              className="sr-only"
            />
            <Icon aria-hidden="true" className="size-4" />
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function nodeLabel(node: { id: string; type: string; role?: unknown }): string {
  const role = typeof node.role === "string" && node.role !== "" ? `, ${node.role}` : "";
  return `${node.id} (${node.type}${role})`;
}

function ParameterBlock({
  index,
  param,
  spec,
  manifests,
  promptArguments,
  steps,
  placed,
  keyInvalid,
  onChange,
  onRemove,
}: {
  index: number;
  param: ParamState;
  spec: Json;
  manifests: NodeManifest[];
  promptArguments: Record<string, string[]>;
  steps: ReturnType<typeof allSpecNodes>;
  placed: Placed;
  keyInvalid: boolean;
  onChange: (fields: Partial<ParamState>) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const n = index + 1;
  const messages = (field: string) => placed.get(`${index}:${field}`) ?? [];
  const keyMessages = keyInvalid
    ? ["Use lower-case letters, digits and _, starting with a letter (40 at most)."]
    : messages("key");

  const fieldsOf = (node: string): BindableField[] =>
    node === ""
      ? []
      : bindableFields(spec, node === WORKFLOW ? null : node, manifests, promptArguments);
  const first = param.targets[0];
  const firstKind: Kind | null =
    first && isComplete(first)
      ? (fieldsOf(first.node).find((f) => f.path === first.path)?.kind ?? null)
      : null;

  function setTarget(i: number, target: TargetDraft) {
    onChange({ targets: param.targets.map((t, j) => (j === i ? target : t)) });
  }

  const firstValue = first && isComplete(first) ? currentValue(spec, asTarget(first)) : undefined;

  return (
    <div
      role="group"
      aria-label={`Parameter ${n}`}
      className="flex flex-col gap-3 rounded-lg border border-border p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-body font-medium text-foreground">Parameter {n}</h4>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={`Remove parameter ${n}`}
          onClick={onRemove}
        >
          <Trash2Icon aria-hidden="true" />
        </Button>
      </div>
      <Field>
        <FieldLabel htmlFor={`${id}-title`}>Title</FieldLabel>
        <Input
          id={`${id}-title`}
          value={param.title}
          maxLength={80}
          autoComplete="off"
          onChange={(e) =>
            onChange({
              title: e.target.value,
              ...(param.keyEdited ? {} : { key: keyFromTitle(e.target.value) }),
            })
          }
        />
      </Field>
      <Field data-invalid={keyMessages.length > 0 ? true : undefined}>
        <FieldLabel htmlFor={`${id}-key`}>Key</FieldLabel>
        <Input
          id={`${id}-key`}
          value={param.key}
          maxLength={40}
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          aria-invalid={keyMessages.length > 0 ? true : undefined}
          aria-describedby={keyMessages.length > 0 ? `${id}-key-error` : undefined}
          onChange={(e) => onChange({ key: e.target.value, keyEdited: true })}
        />
        {keyMessages.length > 0 ? (
          <FieldMessage id={`${id}-key-error`}>{keyMessages.join(" ")}</FieldMessage>
        ) : null}
      </Field>
      <Field>
        <FieldLabel htmlFor={`${id}-help`}>Help (optional)</FieldLabel>
        <Input
          id={`${id}-help`}
          value={param.help}
          maxLength={PARAMETER_HELP_MAX}
          autoComplete="off"
          onChange={(e) => onChange({ help: e.target.value })}
        />
      </Field>
      <div className="flex items-center gap-2">
        <Checkbox
          id={`${id}-required`}
          checked={param.required}
          onCheckedChange={(checked) => onChange({ required: checked === true })}
        />
        <label htmlFor={`${id}-required`} className="text-body text-foreground">
          Required
        </label>
      </div>
      <div className="flex flex-col gap-2">
        <p className="text-caption font-medium text-muted-foreground">Sets</p>
        {param.targets.map((target, t) => {
          const fields = fieldsOf(target.node);
          const targetMessages = messages(`targets[${t}]`);
          return (
            <div key={t} className="flex flex-col gap-1.5">
              <div className="flex items-center gap-2">
                <div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-2">
                  <NativeSelect
                    className="w-full"
                    aria-label={`Target ${t + 1} step`}
                    value={target.node}
                    onChange={(e) => setTarget(t, { node: e.target.value, path: "" })}
                  >
                    <NativeSelectOption value="">Choose a step</NativeSelectOption>
                    <NativeSelectOption value={WORKFLOW}>
                      Workflow (name, description)
                    </NativeSelectOption>
                    {steps.map((s) => (
                      <NativeSelectOption key={s.id} value={s.id}>
                        {nodeLabel(s as { id: string; type: string; role?: unknown })}
                      </NativeSelectOption>
                    ))}
                  </NativeSelect>
                  <NativeSelect
                    className="w-full"
                    aria-label={`Target ${t + 1} field`}
                    value={target.path}
                    disabled={target.node === ""}
                    aria-invalid={targetMessages.length > 0 ? true : undefined}
                    aria-describedby={targetMessages.length > 0 ? `${id}-t${t}-error` : undefined}
                    onChange={(e) => setTarget(t, { ...target, path: e.target.value })}
                  >
                    <NativeSelectOption value="">Choose a field</NativeSelectOption>
                    {fields.map((f) => {
                      const reason =
                        f.refusal ??
                        (t > 0 && firstKind && f.kind && mergeKinds(firstKind, f.kind) === null
                          ? "takes a different kind of value"
                          : null);
                      return (
                        <NativeSelectOption
                          key={f.path}
                          value={f.path}
                          disabled={reason !== null && f.path !== target.path}
                        >
                          {f.path} · {reason ?? (f.kind ? KIND_LABEL[f.kind.kind] : "")}
                        </NativeSelectOption>
                      );
                    })}
                  </NativeSelect>
                </div>
                {param.targets.length > 1 ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={`Remove target ${t + 1} of parameter ${n}`}
                    onClick={() => onChange({ targets: param.targets.filter((_, j) => j !== t) })}
                  >
                    <XIcon aria-hidden="true" />
                  </Button>
                ) : null}
              </div>
              {targetMessages.length > 0 ? (
                <FieldMessage id={`${id}-t${t}-error`}>{targetMessages.join(" ")}</FieldMessage>
              ) : null}
            </div>
          );
        })}
        {firstKind ? (
          <FieldDescription data-testid="default-value">
            Takes: {KIND_LABEL[firstKind.kind]}. Default: <DefaultValue value={firstValue} />
          </FieldDescription>
        ) : null}
        <div>
          <Button
            type="button"
            variant="outline"
            disabled={param.targets.length >= MAX_TARGETS || !first || !isComplete(first)}
            onClick={() => onChange({ targets: [...param.targets, { node: "", path: "" }] })}
          >
            <PlusIcon aria-hidden="true" data-icon="inline-start" />
            Add another target
          </Button>
        </div>
      </div>
    </div>
  );
}

/** The version's current value of the field, which the template starts from. */
function DefaultValue({ value }: { value: unknown }) {
  if (value === undefined || value === null) {
    return <span className="text-muted-foreground">Unset</span>;
  }
  if (typeof value === "object") return <JsonView value={value} openDepth={1} />;
  return (
    <span className="break-words whitespace-pre-wrap text-foreground">
      {String(value).slice(0, 300)}
    </span>
  );
}

"use client";

import { ListChecksIcon, LockIcon, PencilLineIcon, Trash2Icon } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { IdChip, Percent } from "@/components/display";
import { JsonView } from "@/components/json-view";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";

import {
  useCases,
  useDeleteCase,
  useRubric,
  useSaveCase,
  useSaveRubric,
  type CaseDefinition,
  type CaseResult,
  type GoldenCase,
} from "./evaluation-api";
import { JudgeFloorNote } from "./floor-note";
import { ProblemsAlert } from "./gate-result";

/**
 * A workflow's golden cases and rubric (17.3): each case with its last result, added or replaced
 * from a JSON file, and deleted after a confirmation. A sealed case shows its name, result and
 * run only; the API sends no more.
 */

export const SEALED_HELP =
  "A sealed case shows only its name, result and runs: never what it expects, which checks failed or the judge's reasons. It cannot be unsealed.";

interface Props {
  workspaceId: string;
  workflowId: string;
}

export function GoldenCasesSheet({
  open,
  onOpenChange,
  ...props
}: Props & { open: boolean; onOpenChange: (open: boolean) => void }) {
  const wide = useMediaQuery(MD_UP);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        size="md"
        className="gap-0 p-0 data-[side=bottom]:h-svh"
        data-testid="golden-cases-sheet"
      >
        <SheetHeader className="border-b">
          <SheetTitle>Golden cases</SheetTitle>
          <SheetDescription>
            A version is run on these before it is published, and refused when a case gets worse.
          </SheetDescription>
          <Link
            href={`/evals/workflows/${encodeURIComponent(props.workflowId)}`}
            className="w-fit text-meta font-medium text-foreground underline underline-offset-4"
          >
            Scores over versions
          </Link>
        </SheetHeader>
        {/* Mounted only while open, so a closed sheet asks for nothing. */}
        <Body {...props} />
      </SheetContent>
    </Sheet>
  );
}

function Body({ workspaceId, workflowId }: Props) {
  const cases = useCases(workspaceId, workflowId);
  const remove = useDeleteCase(workspaceId, workflowId);
  const [replacing, setReplacing] = useState<GoldenCase | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  let list;
  if (cases.isError) {
    list = <ErrorState message={cases.error.message} onRetry={() => void cases.refetch()} />;
  } else if (!cases.data) {
    list = <LoadingState rows={3} label="Loading golden cases…" />;
  } else if (cases.data.items.length === 0) {
    list = (
      <EmptyState
        icon={ListChecksIcon}
        message="No golden cases yet."
        description="Add one from a file below, or save one from a stopped run."
      />
    );
  } else {
    list = (
      <ul aria-label="Cases" className="flex flex-col gap-2">
        {cases.data.items.map((item) => (
          <CaseRow
            key={item.id}
            item={item}
            onReplace={() => setReplacing(item)}
            onDelete={() => setDeleting(item.id)}
          />
        ))}
      </ul>
    );
  }
  const full =
    cases.data !== undefined && cases.data.items.length >= cases.data.max_cases && !replacing;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto p-4">
      {list}
      <JudgeFloorNote workspaceId={workspaceId} workflowId={workflowId} />
      {remove.error ? <ProblemsAlert error={remove.error} /> : null}
      {full ? (
        <p className="text-meta text-foreground-secondary">
          A workflow has at most {cases.data?.max_cases} cases. Delete one to add another.
        </p>
      ) : (
        <CaseForm
          key={replacing?.id ?? "new"}
          workspaceId={workspaceId}
          workflowId={workflowId}
          replacing={replacing}
          onDone={() => setReplacing(null)}
        />
      )}
      <Rubric workspaceId={workspaceId} workflowId={workflowId} />
      <Confirm
        open={deleting !== null}
        title={`Delete case ${deleting}?`}
        description="Versions are no longer run on it. The deletion is kept in the audit log and listed when you next publish."
        action="Delete"
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (deleting) remove.mutate(deleting);
          if (deleting === replacing?.id) setReplacing(null);
          setDeleting(null);
        }}
      />
    </div>
  );
}

function Confirm({
  open,
  title,
  description,
  action,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  title: string;
  description: string;
  action: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <AlertDialog open={open} onOpenChange={(next) => (next ? null : onCancel())}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onConfirm}>
            {action}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

const RESULT = {
  passed: { status: "succeeded", label: "Passed" },
  failed: { status: "failed", label: "Failed" },
  error: { status: "failed", label: "Not judged" },
} as const;

function LastResult({ result }: { result: CaseResult }) {
  const missed = (result.items ?? []).filter((i) => !i.held);
  return (
    <div className="flex flex-col gap-1">
      <span className="flex flex-wrap items-center gap-2 text-meta text-foreground-secondary">
        <StatusBadge {...RESULT[result.status]} />
        {result.score != null ? <Percent value={result.score} /> : null}
        <span>on version {result.version}</span>
        {result.run_id ? (
          <IdChip id={result.run_id} label="run" href={`/runs/${result.run_id}`} />
        ) : null}
      </span>
      {result.error ? (
        <p className="text-meta break-words text-foreground">{result.error}</p>
      ) : null}
      {missed.length > 0 ? (
        <ul aria-label="Checks that failed" className="flex flex-col gap-0.5 text-meta">
          {missed.map((item, i) => (
            <li key={i} className="break-words text-foreground">
              {item.what}: {item.reason}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function CaseRow({
  item,
  onReplace,
  onDelete,
}: {
  item: GoldenCase;
  onReplace: () => void;
  onDelete: () => void;
}) {
  return (
    <li
      data-testid={`case-${item.id}`}
      className="flex flex-col gap-2 rounded-lg border border-border p-3"
    >
      <div className="flex items-center gap-2">
        <span className="min-w-0 font-mono text-body font-medium break-all text-foreground">
          {item.id}
        </span>
        {item.sealed ? (
          <Badge variant="outline">
            <LockIcon aria-hidden="true" data-icon="inline-start" />
            Sealed
          </Badge>
        ) : null}
        <span className="ml-auto flex shrink-0 gap-1">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={`Replace case ${item.id}`}
            onClick={onReplace}
          >
            <PencilLineIcon aria-hidden="true" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={`Delete case ${item.id}`}
            onClick={onDelete}
          >
            <Trash2Icon aria-hidden="true" />
          </Button>
        </span>
      </div>
      {item.last_result ? (
        <LastResult result={item.last_result} />
      ) : (
        <p className="text-meta text-foreground-secondary">Not run yet</p>
      )}
      {item.definition ? <JsonView value={item.definition} openDepth={0} /> : null}
    </li>
  );
}

/** A JSON object chosen as a file or pasted. A chosen file fills the text box. */
function JsonInput({
  fileLabel,
  textLabel,
  value,
  onChange,
}: {
  fileLabel: string;
  textLabel: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <>
      <Field>
        <FieldLabel htmlFor={`${id}-file`}>{fileLabel}</FieldLabel>
        <Input
          id={`${id}-file`}
          type="file"
          accept=".json,application/json"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void file.text().then(onChange);
          }}
        />
      </Field>
      <Field>
        <FieldLabel htmlFor={`${id}-text`}>{textLabel}</FieldLabel>
        <Textarea
          id={`${id}-text`}
          rows={5}
          spellCheck={false}
          className="max-h-64 font-mono"
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      </Field>
    </>
  );
}

/** The text as a JSON object, or null. */
function parseObject(text: string): CaseDefinition | null {
  try {
    const value: unknown = JSON.parse(text);
    return value && typeof value === "object" && !Array.isArray(value)
      ? (value as CaseDefinition)
      : null;
  } catch {
    return null;
  }
}

const NOT_JSON = new Error("This is not a JSON object.");

function CaseForm({
  workspaceId,
  workflowId,
  replacing,
  onDone,
}: Props & { replacing: GoldenCase | null; onDone: () => void }) {
  const id = useId();
  const save = useSaveCase(workspaceId, workflowId);
  const [text, setText] = useState("");
  const [sealed, setSealed] = useState(replacing?.sealed ?? false);
  const [invalid, setInvalid] = useState(false);
  const [overwriting, setOverwriting] = useState<{
    definition: CaseDefinition;
    form: HTMLFormElement;
  } | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const definition = parseObject(text);
    setInvalid(definition === null);
    if (!definition) return;
    // Replacing overwrites the case, and a sealed one cannot be read back.
    if (replacing) setOverwriting({ definition, form });
    else await store(definition, form);
  }

  async function store(definition: CaseDefinition, form: HTMLFormElement) {
    try {
      const saved = await save.mutateAsync({ caseId: replacing?.id, definition, sealed });
      toast.success(`${replacing ? "Replaced" : "Added"} case ${saved.id}`);
      form.reset();
      setText("");
      setSealed(false);
      onDone();
    } catch {
      // Shown below, from `save.error`.
    }
  }

  const error = invalid ? NOT_JSON : save.error;
  const title = replacing ? `Replace case ${replacing.id}` : "Add a case";
  return (
    <form onSubmit={onSubmit} aria-labelledby={`${id}-title`} className="flex flex-col gap-3">
      <h3 id={`${id}-title`} className="text-caption font-medium text-muted-foreground">
        {title}
      </h3>
      <JsonInput
        fileLabel="Case file (JSON)"
        textLabel="Case JSON"
        value={text}
        onChange={(value) => {
          setText(value);
          setInvalid(false);
        }}
      />
      <p className="text-meta text-foreground-secondary">
        <span className="font-mono">min_judge</span> (0 to 1) sets a floor on the judge&apos;s score
        and needs a rubric. Without one the content is not judged: only the fixed checks are
        compared, and a thinner answer can pass.
      </p>
      <Field>
        <div className="flex items-center gap-2">
          <Checkbox
            id={`${id}-sealed`}
            checked={sealed}
            disabled={replacing?.sealed}
            onCheckedChange={(checked) => setSealed(checked === true)}
            aria-describedby={`${id}-sealed-help`}
          />
          <label htmlFor={`${id}-sealed`} className="text-body text-foreground">
            Sealed
          </label>
        </div>
        <FieldDescription id={`${id}-sealed-help`}>{SEALED_HELP}</FieldDescription>
      </Field>
      {error ? <ProblemsAlert error={error} /> : null}
      <Confirm
        open={overwriting !== null}
        title={`Replace case ${replacing?.id}?`}
        description="What it expected is overwritten. The replacement is kept in the audit log and listed when you next publish."
        action="Replace"
        onCancel={() => setOverwriting(null)}
        onConfirm={() => {
          if (overwriting) void store(overwriting.definition, overwriting.form);
          setOverwriting(null);
        }}
      />
      <div className="flex gap-2">
        <Button type="submit" disabled={text.trim() === "" || save.isPending}>
          {save.isPending ? "Saving…" : replacing ? "Replace case" : "Add case"}
        </Button>
        {replacing ? (
          <Button type="button" variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
  );
}

function Rubric({ workspaceId, workflowId }: Props) {
  const id = useId();
  const rubric = useRubric(workspaceId, workflowId);
  const save = useSaveRubric(workspaceId, workflowId);
  const [text, setText] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [removing, setRemoving] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const value = parseObject(text);
    setInvalid(value === null);
    if (!value) return;
    try {
      await save.mutateAsync(value);
      toast.success("Rubric saved");
      form.reset();
      setText("");
    } catch {
      // Shown below, from `save.error`.
    }
  }

  const error = invalid ? NOT_JSON : save.error;
  let current;
  if (rubric.isError) {
    current = <ErrorState message={rubric.error.message} onRetry={() => void rubric.refetch()} />;
  } else if (!rubric.data) {
    current = <LoadingState rows={2} label="Loading the rubric…" />;
  } else if (!rubric.data.rubric) {
    current = (
      <p className="text-meta text-foreground-secondary">
        No rubric. A case needs one to set <span className="font-mono">min_judge</span>.
      </p>
    );
  } else {
    current = (
      <div className="flex flex-col items-start gap-2">
        <JsonView value={rubric.data.rubric} openDepth={1} />
        <Button type="button" variant="outline" size="sm" onClick={() => setRemoving(true)}>
          <Trash2Icon aria-hidden="true" data-icon="inline-start" />
          Remove rubric
        </Button>
      </div>
    );
  }
  return (
    <section aria-labelledby={`${id}-title`} className="flex flex-col gap-3 border-t pt-4">
      <h3 id={`${id}-title`} className="text-caption font-medium text-muted-foreground">
        Rubric
      </h3>
      {current}
      <form onSubmit={onSubmit} aria-label="Rubric" className="flex flex-col gap-3">
        <JsonInput
          fileLabel="Rubric file (JSON)"
          textLabel="Rubric JSON"
          value={text}
          onChange={(value) => {
            setText(value);
            setInvalid(false);
          }}
        />
        {error ? <ProblemsAlert error={error} /> : null}
        <div>
          <Button type="submit" variant="outline" disabled={text.trim() === "" || save.isPending}>
            Save rubric
          </Button>
        </div>
      </form>
      <Confirm
        open={removing}
        title="Remove the rubric?"
        description="The judge no longer scores this workflow's cases. The change is kept in the audit log."
        action="Remove"
        onCancel={() => setRemoving(false)}
        onConfirm={() => {
          setRemoving(false);
          setInvalid(false);
          save.mutate(null);
        }}
      />
    </section>
  );
}

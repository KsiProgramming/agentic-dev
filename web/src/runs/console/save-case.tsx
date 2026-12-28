"use client";

import { FlaskConicalIcon } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Duration, Money } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import type { components } from "@/api/schema";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";
import { repoLabel } from "@/runs/summaries";
import { useCaseProposal, useSaveCase, type CaseProposal } from "@/workflows/evaluation-api";
import { ProblemsAlert } from "@/workflows/gate-result";
import { SEALED_HELP } from "@/workflows/golden-cases-sheet";

interface Props {
  workspaceId: string;
  workflowId: string;
  runId: string;
  /** The run's gates, where a case run may be told to stop. */
  gates: string[];
}

/** "Save as golden case" (17.3): a case proposed from the run, checked by a person before it is
 * stored. Nothing the run produced is expected unless it is ticked. */
export function SaveCaseButton(props: Props) {
  const [open, setOpen] = useState(false);
  const wide = useMediaQuery(MD_UP);
  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-label="Save as golden case"
        onClick={() => setOpen(true)}
      >
        <FlaskConicalIcon aria-hidden="true" data-icon="inline-start" />
        <span className="max-sm:sr-only">Save as golden case</span>
      </Button>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent
          side={wide ? "right" : "bottom"}
          size="md"
          className="gap-0 p-0 data-[side=bottom]:h-svh"
          data-testid="save-case-sheet"
        >
          <SheetHeader className="border-b">
            <SheetTitle>Save as golden case</SheetTitle>
            <SheetDescription>
              Later versions of the workflow are run on it before they are published.
            </SheetDescription>
          </SheetHeader>
          <Proposal {...props} onDone={() => setOpen(false)} />
        </SheetContent>
      </Sheet>
    </>
  );
}

function Proposal({ onDone, ...props }: Props & { onDone: () => void }) {
  const proposal = useCaseProposal(props.workspaceId, props.workflowId, props.runId);
  if (proposal.isError) {
    return (
      <div className="p-4">
        <ErrorState message={proposal.error.message} onRetry={() => void proposal.refetch()} />
      </div>
    );
  }
  if (!proposal.data) {
    return (
      <div className="p-4">
        <LoadingState rows={5} label="Reading the run…" />
      </div>
    );
  }
  return <CaseForm {...props} proposal={proposal.data} onDone={onDone} />;
}

type Finding = components["schemas"]["ExpectedFinding"];

interface Proposed {
  id: string;
  input: string;
  repo: string;
  sha: string;
  budget_usd: number;
  timeout_s: number;
  usual?: { tool_calls?: number | null; cost_usd?: number | null; seconds?: number | null } | null;
  expect: { ends: string };
}

function toggle<T>(set: Set<T>, value: T, on: boolean): Set<T> {
  const next = new Set(set);
  if (on) next.add(value);
  else next.delete(value);
  return next;
}

function Tick({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <li className="flex items-start gap-2">
      <Checkbox
        id={id}
        checked={checked}
        onCheckedChange={(value) => onChange(value === true)}
        className="mt-0.5"
      />
      <label htmlFor={id} className="min-w-0 font-mono text-caption break-all text-foreground">
        {label}
      </label>
    </li>
  );
}

const findingLabel = (f: Finding) =>
  `${f.path}${f.line != null ? `:${f.line}` : ""} · ${f.categories.join(", ")} · ${f.min_severity}`;

function CaseForm({
  workspaceId,
  workflowId,
  gates,
  proposal,
  onDone,
}: Props & { proposal: CaseProposal; onDone: () => void }) {
  const formId = useId();
  const save = useSaveCase(workspaceId, workflowId);
  const proposed = proposal.case as unknown as Proposed;
  const [name, setName] = useState(proposed.id);
  const [ends, setEnds] = useState(proposed.expect.ends);
  const [only, setOnly] = useState("");
  const [files, setFiles] = useState<Set<string>>(new Set());
  const [findings, setFindings] = useState<Set<number>>(new Set());
  const [budget, setBudget] = useState(String(proposed.budget_usd));
  const [timeout, setTimeoutS] = useState(String(proposed.timeout_s));
  const [sealed, setSealed] = useState(false);
  const stops = [...new Set([proposed.expect.ends, ...gates, "completed"])];
  const usual = proposed.usual;

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const globs = only
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const definition = {
      ...proposal.case,
      id: name.trim(),
      budget_usd: Number(budget),
      timeout_s: Number(timeout),
      expect: {
        ...(proposal.case.expect as Record<string, unknown>),
        ends,
        only_changes: globs.length > 0 ? globs : null,
        files: proposal.found_files.filter((f) => files.has(f)),
        findings: proposal.found_findings.filter((_, i) => findings.has(i)),
      },
    } as CaseProposal["case"];
    try {
      const saved = await save.mutateAsync({ definition, sealed });
      toast.success(`Saved golden case ${saved.id}`);
      onDone();
    } catch {
      // Shown in the form, from `save.error`.
    }
  }

  return (
    <form
      onSubmit={onSubmit}
      noValidate
      className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4"
    >
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-meta">
        <dt className="text-muted-foreground">Repository</dt>
        <dd className="font-mono break-all">{repoLabel(proposed.repo)}</dd>
        <dt className="text-muted-foreground">Commit</dt>
        <dd className="font-mono break-all">{proposed.sha}</dd>
        <dt className="text-muted-foreground">Input</dt>
        <dd className="break-words whitespace-pre-wrap">{proposed.input || "None"}</dd>
      </dl>
      <Field>
        <FieldLabel htmlFor={`${formId}-name`}>Name</FieldLabel>
        <Input
          id={`${formId}-name`}
          className="font-mono"
          value={name}
          maxLength={60}
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => setName(e.target.value)}
        />
        <FieldDescription>Lower-case letters, digits and hyphens.</FieldDescription>
      </Field>
      <Field>
        <FieldLabel htmlFor={`${formId}-ends`}>Stops at</FieldLabel>
        <NativeSelect id={`${formId}-ends`} value={ends} onChange={(e) => setEnds(e.target.value)}>
          {stops.map((stop) => (
            <NativeSelectOption key={stop} value={stop}>
              {stop === "completed" ? "The end of the run" : stop}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <Field>
        <FieldLabel htmlFor={`${formId}-only`}>Allowed changes (optional)</FieldLabel>
        <Textarea
          id={`${formId}-only`}
          rows={2}
          spellCheck={false}
          className="font-mono"
          value={only}
          onChange={(e) => setOnly(e.target.value)}
        />
        <FieldDescription>
          One glob per line, such as docs/**. Any other changed file fails the case.
        </FieldDescription>
      </Field>
      <fieldset className="flex flex-col gap-2">
        <legend className="mb-2 text-body font-medium text-foreground">
          Files the run must write
        </legend>
        <p className="text-meta text-foreground-secondary">
          Tick only what is really right: nothing is expected otherwise.
        </p>
        {proposal.found_files.length === 0 ? (
          <p className="text-meta text-foreground-secondary">The run changed no file.</p>
        ) : (
          <ul className="flex max-h-48 flex-col gap-1.5 overflow-y-auto">
            {proposal.found_files.map((file) => (
              <Tick
                key={file}
                label={file}
                checked={files.has(file)}
                onChange={(on) => setFiles(toggle(files, file, on))}
              />
            ))}
          </ul>
        )}
      </fieldset>
      {proposal.found_findings.length > 0 ? (
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-2 text-body font-medium text-foreground">
            Findings the run must report
          </legend>
          <ul className="flex max-h-48 flex-col gap-1.5 overflow-y-auto">
            {proposal.found_findings.map((finding, i) => (
              <Tick
                key={i}
                label={findingLabel(finding)}
                checked={findings.has(i)}
                onChange={(on) => setFindings(toggle(findings, i, on))}
              />
            ))}
          </ul>
        </fieldset>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field>
          <FieldLabel htmlFor={`${formId}-budget`}>Cost limit (USD)</FieldLabel>
          <Input
            id={`${formId}-budget`}
            type="number"
            min="0"
            step="0.01"
            value={budget}
            onChange={(e) => setBudget(e.target.value)}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor={`${formId}-timeout`}>Time limit (seconds)</FieldLabel>
          <Input
            id={`${formId}-timeout`}
            type="number"
            min="1"
            step="1"
            value={timeout}
            onChange={(e) => setTimeoutS(e.target.value)}
          />
        </Field>
      </div>
      {usual ? (
        <p className="text-meta text-foreground-secondary" data-testid="usual-figures">
          Usual figures, from this one run:
          {usual.tool_calls ? ` ${usual.tool_calls} tool calls` : ""}
          {usual.cost_usd ? (
            <>
              {" · "}
              <Money usd={usual.cost_usd} />
            </>
          ) : null}
          {usual.seconds ? (
            <>
              {" · "}
              <Duration ms={usual.seconds * 1000} />
            </>
          ) : null}
        </p>
      ) : null}
      <Field>
        <div className="flex items-center gap-2">
          <Checkbox
            id={`${formId}-sealed`}
            checked={sealed}
            onCheckedChange={(value) => setSealed(value === true)}
          />
          <label htmlFor={`${formId}-sealed`} className="text-body text-foreground">
            Sealed
          </label>
        </div>
        <FieldDescription>{SEALED_HELP}</FieldDescription>
      </Field>
      {save.error ? <ProblemsAlert error={save.error} /> : null}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" disabled={name.trim() === "" || save.isPending}>
          {save.isPending ? "Saving…" : "Save case"}
        </Button>
      </div>
    </form>
  );
}

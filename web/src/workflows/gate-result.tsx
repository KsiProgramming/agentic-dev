"use client";

import { CircleAlertIcon, LoaderCircleIcon, LockIcon, PlayIcon } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { IdChip, Money, Percent, RelativeTime } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
import { StatusBadge, type RunStatus } from "@/components/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { useGithubUser } from "@/api/queries";
import { copilotOptions } from "@/runs/new-run/provider-choice";
import { useDefaultProvider } from "@/runs/new-run/use-default-provider";

import {
  isActive,
  OVERRIDE_MAX,
  problemsOf,
  useCancelEvaluation,
  useGate,
  useStartEvaluation,
  type Evaluation,
  type Gate,
  type GateCase,
  type GateOverride,
  type GateRecord,
  type PublishTarget,
} from "./evaluation-api";
import { JudgeFloorNote } from "./floor-note";

/** What the gate said when a version was published or offered. No record: not evaluated. */
export function gateRecordText(record: GateRecord | null | undefined): string {
  switch (record?.state) {
    case "passed":
      return "Passed its cases";
    case "no_worse":
      return "No case got worse";
    case "override":
      return record.override_reason
        ? `Published with an override: ${record.override_reason}`
        : "Published with an override";
    default:
      return "Not evaluated";
  }
}

/** A refusal or a failure with the server's list of problems, as text. */
export function ProblemsAlert({ error }: { error: Error }) {
  const problems = problemsOf(error);
  return (
    <Alert variant="destructive">
      <CircleAlertIcon aria-hidden="true" />
      <AlertTitle>{error.message}</AlertTitle>
      {problems.length > 0 ? (
        <AlertDescription>
          <ul aria-label="Problems" className="flex flex-col gap-1">
            {problems.map((problem, i) => (
              <li key={i} className="break-words">
                {problem}
              </li>
            ))}
          </ul>
        </AlertDescription>
      ) : null}
    </Alert>
  );
}

interface Choice {
  workspaceId: string;
  workflowId: string;
  version: number;
  target: PublishTarget;
}

/** The gate of one publication: what it says, and the reason of an override. */
export function useGateChoice({ enabled, ...of }: Choice & { enabled: boolean }) {
  const [reason, setReason] = useState("");
  const [chosen, setChosen] = useState<string | null>(null);
  // A reason belongs to one opening of one version's dialog: never carry it to the next.
  const opening = `${of.version}:${of.target}:${enabled}`;
  const [shown, setShown] = useState(opening);
  if (shown !== opening) {
    setShown(opening);
    setReason("");
    setChosen(null);
  }
  const [provider, connectionId] = chosen?.split(":") ?? [];
  const gate = useGate({
    ...of,
    provider: provider as Evaluation["provider"] | undefined,
    enabled,
  });
  const data = gate.data;
  const refused = data !== undefined && !data.allowed;
  const overriding = refused && data.overridable;
  const override: GateOverride | undefined =
    overriding && reason.trim() !== "" ? { reason: reason.trim() } : undefined;
  return {
    ...of,
    gate,
    reason,
    setReason,
    chosen,
    setChosen,
    provider: provider as Evaluation["provider"] | undefined,
    connectionId,
    overriding,
    override,
    /** A refused version waits for its cases, or for the reason of an override. The server
     * checks again on publish, so a gate that could not be loaded blocks nothing here. */
    blocked: refused && override === undefined,
  };
}

export type GateChoice = ReturnType<typeof useGateChoice>;

const VERDICT: Record<GateCase["verdict"], { status: RunStatus; label: string }> = {
  worse: { status: "failed", label: "Worse" },
  not_judged: { status: "failed", label: "Could not be judged" },
  not_run: { status: "queued", label: "Not run" },
  ok: { status: "succeeded", label: "Not worse" },
};

const RESULT = { passed: "Passed", failed: "Failed", error: "Not judged" } as const;

const FLOOR = { min_judge: "Judge", min_trajectory: "Trajectory" } as const;

function ScoreLine({ label, score }: { label: string; score: GateCase["before"] }) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="flex flex-wrap items-center gap-x-2 text-foreground">
        {score ? (
          <>
            <span>{RESULT[score.status]}</span>
            {score.score != null ? <Percent value={score.score} /> : null}
            {score.run_id ? (
              <IdChip id={score.run_id} label="run" href={`/runs/${score.run_id}`} />
            ) : null}
            {(score.unmet ?? []).map((u) => {
              // 66.7% under a floor of 67% must not read "67%, floor 67%".
              const digits = Math.round(u.score * 100) === Math.round(u.floor * 100) ? 2 : 0;
              return (
                <span key={u.check} className="basis-full">
                  {FLOOR[u.check]} floor not met: <Percent value={u.score} digits={digits} />, floor{" "}
                  <Percent value={u.floor} digits={digits} />
                </span>
              );
            })}
          </>
        ) : (
          <span className="text-foreground-secondary">No result</span>
        )}
      </dd>
    </>
  );
}

function CaseVerdicts({ results }: { results: GateCase[] }) {
  // What refuses first.
  const order = Object.keys(VERDICT);
  const sorted = [...results].sort((a, b) => order.indexOf(a.verdict) - order.indexOf(b.verdict));
  return (
    <ul aria-label="Case results" className="flex flex-col gap-2">
      {sorted.map((c) => (
        <li
          key={c.case}
          data-testid={`gate-case-${c.case}`}
          className="flex flex-col gap-1.5 rounded-md border border-border p-2"
        >
          <span className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 font-mono text-caption font-medium break-all text-foreground">
              {c.case}
            </span>
            {c.sealed ? (
              <Badge variant="outline">
                <LockIcon aria-hidden="true" data-icon="inline-start" />
                Sealed
              </Badge>
            ) : null}
            <StatusBadge {...VERDICT[c.verdict]} />
          </span>
          {c.before || c.after ? (
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
              <ScoreLine label="Before" score={c.before} />
              <ScoreLine label="After" score={c.after} />
            </dl>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

const CHANGE = {
  "workflow.case_added": "Added",
  "workflow.case_replaced": "Replaced",
  "workflow.case_deleted": "Deleted",
  "workflow.rubric_changed": "Rubric changed",
} as const;

function Changes({ changes }: { changes: Gate["changes"] }) {
  if (changes.length === 0) return null;
  return (
    <div className="flex flex-col gap-1">
      <p className="text-caption font-medium text-muted-foreground">
        Case changes since the last publish
      </p>
      <ul aria-label="Case changes" className="flex flex-col gap-0.5">
        {changes.map((change, i) => (
          <li key={i} className="flex flex-wrap gap-x-1 text-foreground-secondary">
            <span>{CHANGE[change.action]}</span>
            {change.case ? <span className="font-mono">{change.case}</span> : null}
            <span aria-hidden="true">·</span>
            <RelativeTime iso={change.at} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function headline(data: Gate): string {
  if (data.cases === 0) return "Not evaluated: this workflow has no golden cases.";
  if (data.code === "not_evaluated") {
    return `Version ${data.version} has not been evaluated on its golden cases.`;
  }
  if (data.code === "evaluation_incomplete") return "A golden case could not be judged.";
  if (data.code === "scored_worse") {
    return `Version ${data.version} does worse on the golden cases than version ${data.previous_version}.`;
  }
  return gateRecordText({ state: data.state ?? "not_evaluated", cases: data.cases, passed: 0 });
}

/** The gate in a publish dialog: its state, "Run cases" with what it costs, the live progress,
 * each case before and after, what changed in the cases, and the override with its reason. */
export function GateResult({ choice }: { choice: GateChoice }) {
  const id = useId();
  const { gate } = choice;
  const data = gate.data;
  let body;
  if (gate.isError && !data) {
    body = <ErrorState message={gate.error.message} onRetry={() => void gate.refetch()} />;
  } else if (!data) {
    body = <LoadingState rows={2} label="Checking the golden cases…" />;
  } else {
    body = (
      <>
        <p role="status" className="flex items-start gap-1.5 text-foreground">
          {data.allowed ? null : (
            <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          )}
          <span>{headline(data)}</span>
        </p>
        {data.cases > 0 ? (
          <>
            <JudgeFloorNote workspaceId={choice.workspaceId} workflowId={choice.workflowId} />
            <Run choice={choice} data={data} />
          </>
        ) : null}
        {data.results.length > 0 ? <CaseVerdicts results={data.results} /> : null}
        <Changes changes={data.changes} />
        {choice.overriding ? (
          <Field>
            <FieldLabel htmlFor={id}>Reason to publish anyway</FieldLabel>
            <Textarea
              id={id}
              rows={2}
              required
              maxLength={OVERRIDE_MAX}
              value={choice.reason}
              onChange={(e) => choice.setReason(e.target.value)}
            />
            <FieldDescription>
              Required to publish. Kept in the audit log and shown on the version.
            </FieldDescription>
          </Field>
        ) : null}
      </>
    );
  }
  return (
    <section
      aria-labelledby={`${id}-title`}
      data-testid="gate-result"
      className="flex min-w-0 flex-col gap-3 text-meta"
    >
      <h3 id={`${id}-title`} className="text-caption font-medium text-muted-foreground">
        Golden cases
      </h3>
      {body}
    </section>
  );
}

/** "Run cases" or, while they run, how far they are. */
function Run({ choice, data }: { choice: GateChoice; data: Gate }) {
  const { workspaceId, workflowId, version, target } = choice;
  const selectId = useId();
  const start = useStartEvaluation(workspaceId, workflowId);
  const cancel = useCancelEvaluation(workspaceId, workflowId);
  const fallback = useDefaultProvider({ workspaceId });
  const github = useGithubUser({ workspaceId });
  const accounts = copilotOptions(github.data, github.isError).usable;
  const evaluation = data.evaluation;
  const [cancelling, setCancelling] = useState(false);

  if (evaluation && isActive(evaluation)) {
    const current = evaluation.current;
    return (
      <div data-testid="evaluation-progress" className="flex flex-col items-start gap-1.5">
        <p role="status" className="flex items-center gap-2 text-foreground">
          <LoaderCircleIcon aria-hidden="true" className="size-4 motion-safe:animate-spin" />
          Running cases: {evaluation.done} of {evaluation.planned} done
        </p>
        {current ? (
          <p className="flex flex-wrap items-center gap-x-1 text-foreground-secondary">
            <span className="font-mono">{current.case}</span>
            <span>
              on the {current.side === "previous" ? "previous" : "new"} version
              <span aria-hidden="true"> ·</span>
            </span>
            <Link href={`/runs/${current.run_id}`} className="text-foreground underline">
              Open the run
            </Link>
          </p>
        ) : null}
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={cancel.isPending || evaluation.cancel_requested}
          onClick={() => setCancelling(true)}
        >
          {evaluation.cancel_requested ? "Cancelling…" : "Cancel evaluation"}
        </Button>
        <AlertDialog open={cancelling} onOpenChange={setCancelling}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Cancel the evaluation?</AlertDialogTitle>
              <AlertDialogDescription>
                The run in progress is stopped. Finished runs are kept and may be reused.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Keep running</AlertDialogCancel>
              <AlertDialogAction variant="destructive" onClick={() => cancel.mutate(evaluation.id)}>
                Cancel evaluation
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
        {cancel.error ? <ProblemsAlert error={cancel.error} /> : null}
      </div>
    );
  }

  const value =
    choice.chosen ??
    (fallback.provider === "copilot" && accounts.length > 0
      ? `copilot:${accounts[0].id}`
      : (fallback.provider ?? "claude"));
  const [provider, connection] = value.split(":") as [Evaluation["provider"], string?];
  const { runs, cost_limit_usd, reused } = data.planned;
  return (
    <div className="flex flex-col items-start gap-2">
      {evaluation?.status === "failed" ? (
        <p className="text-foreground">
          The last evaluation failed{evaluation.failure ? `: ${evaluation.failure}` : "."}
        </p>
      ) : null}
      {evaluation?.status === "cancelled" ? (
        <p className="text-foreground-secondary">The last evaluation was cancelled.</p>
      ) : null}
      {accounts.length > 0 ? (
        <Field>
          <FieldLabel htmlFor={selectId}>Run the cases on</FieldLabel>
          <NativeSelect
            id={selectId}
            value={value}
            onChange={(e) => choice.setChosen(e.target.value)}
          >
            <NativeSelectOption value="claude">Claude</NativeSelectOption>
            {accounts.map((a) => (
              <NativeSelectOption key={a.id} value={`copilot:${a.id}`}>
                Copilot of {a.login}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Field>
      ) : null}
      <p data-testid="planned-runs" className="text-foreground-secondary">
        {runs} {runs === 1 ? "run" : "runs"}, cost limit <Money usd={cost_limit_usd} kind="price" />
        . Each case found worse adds up to two runs.
        {reused > 0
          ? ` ${reused} earlier ${reused === 1 ? "result is" : "results are"} reused.`
          : ""}
      </p>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={start.isPending}
        onClick={() =>
          start.mutate({
            version,
            target,
            provider,
            copilot_connection_id: connection ?? null,
          })
        }
      >
        <PlayIcon aria-hidden="true" data-icon="inline-start" />
        {start.isPending ? "Starting…" : "Run cases"}
      </Button>
      {start.error ? <ProblemsAlert error={start.error} /> : null}
    </div>
  );
}

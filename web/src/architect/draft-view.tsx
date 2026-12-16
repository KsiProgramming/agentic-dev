"use client";

import {
  BanIcon,
  CircleCheckIcon,
  LoaderCircleIcon,
  PlayIcon,
  SparklesIcon,
  WorkflowIcon,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent, type ReactNode } from "react";

import { ApiError, codeOf } from "@/api/errors";
import { Duration, IdChip, Money, StatStrip, StatTile, TokenCount } from "@/components/display";
import { PageHeader } from "@/components/page-header";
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
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { useWorkspaceId } from "@/workspace";
import { AgentMessage } from "@/runs/console/agent-message";

import {
  awaitingLaunch,
  isLive,
  useAcceptDraft,
  useCancelDraft,
  useCreateDraft,
  useDraft,
  useDraftEvents,
  fetchGoalFile,
  type Draft,
} from "./api";
import { DraftActivity } from "./draft-activity";
import { DraftNodes } from "./draft-nodes";
import { EstimateBasis, estimateTiles } from "./estimate";
import { GoalFileDisclosure, GoalFileName } from "./goal-file-view";
import { badgeOfDraft, launchText, modeLabel, outcomeText } from "./status";

/** Rounds the Architect gets (the platform's `MAX_ROUNDS`). */
const MAX_ROUNDS = 3;

function Section({
  title,
  count,
  children,
}: {
  title: string;
  count?: number;
  children: ReactNode;
}) {
  return (
    <section className="overflow-hidden rounded-lg border bg-card">
      <h2 className="flex items-baseline gap-2 border-b bg-surface-subtle px-4 py-3 text-section font-semibold">
        {title}
        {count !== undefined ? (
          <span className="text-meta font-normal text-muted-foreground tabular-nums">{count}</span>
        ) : null}
      </h2>
      <div className="px-4 py-2">{children}</div>
    </section>
  );
}

function baseText(draft: Draft): ReactNode {
  if (draft.base.workflow_id) {
    return (
      <>
        Changes <span className="font-mono">{draft.base.workflow_id}</span> from version{" "}
        {draft.base.base_version}
      </>
    );
  }
  return <>New workflow “{draft.base.name}”</>;
}

/** Where a new workflow's draft started: a template (named, as text), or the primitives. An edit
 * starts from the workflow it changes, which `baseText` already says. */
function startText(draft: Draft): ReactNode {
  if (draft.base.workflow_id) return null;
  return draft.based_on ? (
    <span data-testid="draft-based-on">
      Based on{" "}
      <span className="font-medium">
        {draft.based_on.template_name ?? draft.based_on.template_id}
      </span>
    </span>
  ) : (
    <span data-testid="draft-based-on">Built from primitives</span>
  );
}

/** The issues of the last round of a draft that is not valid, or the op that did not apply. Both
 * are the platform's own words about the ops, shown as text. */
function Problems({ draft }: { draft: Draft }) {
  const issues = draft.issues as { code?: string; node_id?: string | null; message?: string }[];
  const opError = draft.op_error as {
    code?: string;
    message?: string;
    node_id?: string | null;
  } | null;
  if (issues.length === 0 && !opError) return null;
  return (
    <Section title="What is still wrong" count={issues.length || 1}>
      <ul className="flex flex-col divide-y divide-divider">
        {opError ? (
          <li className="flex flex-col gap-0.5 py-2.5" data-testid="draft-issue">
            <span className="font-mono text-caption font-medium">{opError.code}</span>
            <p className="max-w-prose text-meta text-foreground-secondary">{opError.message}</p>
          </li>
        ) : null}
        {issues.map((issue, i) => (
          <li key={i} className="flex flex-col gap-0.5 py-2.5" data-testid="draft-issue">
            <span className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-mono text-caption font-medium">{issue.code}</span>
              {issue.node_id ? (
                <span className="font-mono text-caption text-muted-foreground">
                  {issue.node_id}
                </span>
              ) : null}
            </span>
            <p className="max-w-prose text-meta text-foreground-secondary">{issue.message}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function CancelDraftButton({
  workspaceId,
  draft,
  baseUrl,
}: {
  workspaceId: string;
  draft: Draft;
  baseUrl?: string;
}) {
  const cancel = useCancelDraft(workspaceId, draft.id, baseUrl);
  const sent = draft.cancel_requested || cancel.isSuccess;
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button type="button" variant="outline" size="sm" disabled={cancel.isPending || sent}>
          <BanIcon aria-hidden="true" data-icon="inline-start" />
          {sent ? "Cancelling…" : "Cancel draft"}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Cancel this draft?</AlertDialogTitle>
          <AlertDialogDescription>
            The Architect stops within a few seconds. What it cost so far stays on the page, and no
            workflow is created.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep drafting</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={() => cancel.mutate()}>
            Cancel draft
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** What an accept refused with, in a sentence the person can act on. */
function refusalText(err: unknown): string {
  if (!(err instanceof Error)) return String(err);
  if (err instanceof ApiError && codeOf(err.body) === "version_conflict") {
    return `${err.message} Nothing was saved.`;
  }
  return err.message;
}

function AcceptDraft({
  workspaceId,
  draft,
  baseUrl,
  navigate,
  onRefused,
}: {
  workspaceId: string;
  draft: Draft;
  baseUrl?: string;
  navigate: (url: string) => void;
  onRefused: (err: unknown) => void;
}) {
  const accept = useAcceptDraft(workspaceId, draft.id, baseUrl);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(draft.base.name ?? "");
  const [nameError, setNameError] = useState<string | null>(null);
  const nameId = useId();
  const isNew = draft.base.workflow_id === null;

  async function submit(chosen?: string) {
    try {
      const made = await accept.mutateAsync(chosen);
      // The conversation goes on on the canvas, with this draft's thread open (9.5).
      navigate(`/workflows/${encodeURIComponent(made.workflow_id)}?architect=1`);
    } catch (err) {
      if (err instanceof ApiError && codeOf(err.body) === "workflow_exists") {
        setNameError(err.message);
        return;
      }
      setOpen(false);
      onRefused(err);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setNameError("Give the workflow a name.");
      return;
    }
    setNameError(null);
    void submit(name.trim());
  }

  const label = accept.isPending ? "Creating…" : "Create workflow";
  const icon = accept.isPending ? (
    <LoaderCircleIcon
      aria-hidden="true"
      data-icon="inline-start"
      className="motion-safe:animate-spin"
    />
  ) : (
    <WorkflowIcon aria-hidden="true" data-icon="inline-start" />
  );
  if (!isNew) {
    return (
      <Button type="button" size="sm" disabled={accept.isPending} onClick={() => void submit()}>
        {icon}
        {label}
      </Button>
    );
  }
  return (
    <>
      <Button type="button" size="sm" onClick={() => setOpen(true)}>
        <WorkflowIcon aria-hidden="true" data-icon="inline-start" />
        Create workflow
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
            <DialogHeader>
              <DialogTitle>Create the workflow</DialogTitle>
              <DialogDescription>
                It is stored with the draft&apos;s steps and the reason for each. Nothing runs until
                you start a run.
              </DialogDescription>
            </DialogHeader>
            <Field data-invalid={nameError ? true : undefined}>
              <FieldLabel htmlFor={nameId}>Name</FieldLabel>
              <Input
                id={nameId}
                value={name}
                autoComplete="off"
                aria-invalid={nameError ? true : undefined}
                aria-describedby={nameError ? `${nameId}-error` : undefined}
                disabled={accept.isPending}
                onChange={(e) => setName(e.target.value)}
              />
              {nameError ? <FieldMessage id={`${nameId}-error`}>{nameError}</FieldMessage> : null}
            </Field>
            <DialogFooter>
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={accept.isPending}>
                {icon}
                {label}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** A refused accept: why, and what to do about it (a stale base is a new draft). */
function Refusal({
  error,
  onAskAgain,
  asking,
}: {
  error: unknown;
  onAskAgain: () => void;
  asking: boolean;
}) {
  const code = error instanceof ApiError ? codeOf(error.body) : null;
  const again = code === "version_conflict" || code === "draft_no_longer_valid";
  return (
    <Alert variant="destructive" data-testid="accept-refusal">
      <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
        <span role="alert">{refusalText(error)}</span>
        {again ? (
          <Button type="button" variant="outline" size="sm" disabled={asking} onClick={onAskAgain}>
            <SparklesIcon aria-hidden="true" data-icon="inline-start" />
            Draft again
          </Button>
        ) : null}
      </AlertDescription>
    </Alert>
  );
}

/**
 * One draft of the Architect (9.4): the goal as the title, its status, what it cost, each step
 * with the reason it is there, what is still wrong if it is not valid, what the Architect said,
 * and its Activity. While it is queued or running the page reads it again every two seconds and
 * offers Cancel; once it is valid, "Create workflow" accepts it and opens the canvas.
 */
export function DraftView({
  draftId,
  workspaceId: given,
  baseUrl,
  navigate,
}: {
  draftId: string;
  workspaceId?: string;
  baseUrl?: string;
  navigate?: (url: string) => void;
}) {
  const workspaceId = useWorkspaceId(given);
  const router = useRouter();
  const draftQuery = useDraft(workspaceId, draftId, baseUrl);
  const draft = draftQuery.data ?? undefined;
  const events = useDraftEvents(workspaceId, draftId, draft?.status, baseUrl);
  const again = useCreateDraft(workspaceId, baseUrl);
  const [refusal, setRefusal] = useState<unknown>(null);
  const go = navigate ?? ((url: string) => router.push(url));

  if (draftQuery.isPending) return <LoadingState rows={6} label="Loading the draft…" />;
  if (draftQuery.isError) {
    return (
      <ErrorState message={draftQuery.error.message} onRetry={() => void draftQuery.refetch()} />
    );
  }
  if (!draft) {
    return (
      <EmptyState
        icon={SparklesIcon}
        message="There is no such draft."
        description="It may belong to another workspace."
        action={
          <Button asChild>
            <Link href="/workflows">Back to workflows</Link>
          </Button>
        }
      />
    );
  }

  const badge = badgeOfDraft(draft);
  const live = isLive(draft.status);
  const accepted = draft.accepted_workflow_id !== null;
  const usage = draft.usage;
  const outcome = outcomeText(draft);
  const notStarted = launchText(draft);
  const starting = awaitingLaunch(draft);

  async function draftAgain() {
    if (!draft) return;
    try {
      const file = draft.goal_file;
      // An uploaded file is asked again with its text, which only its own route returns.
      const goalFile = file
        ? file.source === "repo" && file.path
          ? { source: "repo" as const, path: file.path }
          : {
              source: "upload" as const,
              name: file.name,
              content: (await fetchGoalFile(workspaceId, draft.id, baseUrl)).text,
            }
        : undefined;
      const next = await again.mutateAsync({
        goal: draft.goal,
        ...(goalFile ? { goal_file: goalFile } : {}),
        repo: draft.repo,
        base: draft.base.workflow_id
          ? { workflow_id: draft.base.workflow_id }
          : { name: draft.base.name ?? "" },
        provider: draft.provider,
        mode: draft.mode,
        ...(draft.budget_usd !== null ? { budget_usd: draft.budget_usd } : {}),
        ...(draft.copilot_connection_id
          ? { copilot_connection_id: draft.copilot_connection_id }
          : {}),
      });
      go(`/workflows/drafts/${encodeURIComponent(next.id)}`);
    } catch (err) {
      setRefusal(err);
    }
  }

  const actions = live ? (
    <CancelDraftButton workspaceId={workspaceId} draft={draft} baseUrl={baseUrl} />
  ) : accepted ? (
    <div className="flex flex-wrap gap-2">
      {draft.run ? (
        <Button asChild size="sm">
          <Link href={`/runs/${encodeURIComponent(draft.run.id)}`}>
            <PlayIcon aria-hidden="true" data-icon="inline-start" />
            Open run
          </Link>
        </Button>
      ) : null}
      <Button asChild size="sm" variant={draft.run ? "outline" : "default"}>
        <Link
          href={`/workflows/${encodeURIComponent(draft.accepted_workflow_id ?? "")}?architect=1`}
        >
          <CircleCheckIcon aria-hidden="true" data-icon="inline-start" />
          Open workflow
        </Link>
      </Button>
    </div>
  ) : draft.status === "valid" ? (
    <AcceptDraft
      workspaceId={workspaceId}
      draft={draft}
      baseUrl={baseUrl}
      navigate={go}
      onRefused={setRefusal}
    />
  ) : null;

  return (
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title={
          <span className="line-clamp-3 break-words">
            {draft.goal.trim() || (draft.goal_file ? `From ${draft.goal_file.name}` : draft.goal)}
          </span>
        }
        aside={<StatusBadge status={badge.status} label={badge.label} />}
        description={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-mono">{draft.repo}</span>
            <span>{baseText(draft)}</span>
            {draft.goal_file ? (
              <span data-testid="draft-goal-file" className="flex min-w-0 items-center gap-1">
                File <GoalFileName file={draft.goal_file} />
              </span>
            ) : null}
            <span data-testid="draft-mode">{modeLabel(draft.mode)}</span>
            {startText(draft)}
            <IdChip id={draft.id} label="draft id" />
          </span>
        }
        actions={actions}
      />
      {refusal ? (
        <Refusal error={refusal} onAskAgain={() => void draftAgain()} asking={again.isPending} />
      ) : null}
      {draft.run ? (
        <Alert data-testid="draft-started">
          <AlertDescription className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span>Started run</span>
            <IdChip id={draft.run.id} label="run" href={`/runs/${draft.run.id}`} />
            <span>
              with no one accepting the draft. Pushes and pull requests still wait for approval.
            </span>
          </AlertDescription>
        </Alert>
      ) : null}
      {starting ? (
        <Alert data-testid="draft-starting">
          <AlertDescription role="status">The Architect is starting the run…</AlertDescription>
        </Alert>
      ) : null}
      {notStarted ? (
        <Alert data-testid="draft-not-started">
          <AlertDescription>{notStarted}</AlertDescription>
        </Alert>
      ) : null}
      {accepted ? (
        <Alert data-testid="draft-accepted">
          <AlertDescription>
            This draft became{" "}
            <Link
              href={`/workflows/${encodeURIComponent(draft.accepted_workflow_id ?? "")}`}
              className="font-mono text-foreground underline"
            >
              {draft.accepted_workflow_id}
            </Link>{" "}
            version {draft.accepted_version}.
          </AlertDescription>
        </Alert>
      ) : null}
      <StatStrip columns={4} label="Draft">
        <StatTile
          label="Rounds"
          value={`${draft.rounds.length} of ${MAX_ROUNDS}`}
          secondary={live ? "Checked as they come in" : "Proposals the platform checked"}
        />
        <StatTile
          label="Duration"
          value={<Duration ms={draft.active_ms} />}
          secondary={live ? "So far" : undefined}
        />
        <StatTile
          label="Tokens"
          value={usage ? <TokenCount value={usage.input_tokens} label="in" /> : "—"}
          secondary={usage ? <TokenCount value={usage.output_tokens} label="out" /> : "None yet"}
        />
        <StatTile
          label="Cost"
          value={
            usage ? (
              <Money
                usage={{
                  inputTokens: usage.input_tokens,
                  outputTokens: usage.output_tokens,
                  cacheReadTokens: 0,
                  cacheWriteTokens: 0,
                  estimatedUsd: usage.cost_usd,
                  costComplete: true,
                  unpricedModels: [],
                  aiCredits: 0,
                }}
              />
            ) : (
              "—"
            )
          }
          secondary={usage?.models.join(", ") || "No model calls yet"}
        />
      </StatStrip>
      {draft.estimate ? (
        <StatStrip columns={2} label="Estimate">
          {estimateTiles(draft.estimate)}
        </StatStrip>
      ) : null}
      {draft.estimate ? (
        <EstimateBasis
          estimate={draft.estimate}
          source={draft.based_on?.template_name ?? draft.base.workflow_id}
        />
      ) : draft.estimate_error ? (
        <p data-testid="estimate-unavailable" className="text-meta text-foreground-secondary">
          Estimate unavailable: the platform could not work it out for this draft.
        </p>
      ) : null}
      {outcome ? (
        <Alert
          variant={draft.status === "valid" ? undefined : "destructive"}
          data-testid="draft-outcome"
        >
          <AlertDescription>{outcome}</AlertDescription>
        </Alert>
      ) : null}
      {live ? (
        <p role="status" className="text-meta text-foreground-secondary">
          {draft.status === "queued"
            ? "Waiting for a worker to pick the draft up…"
            : "The Architect is drafting. This page updates as it works."}
        </p>
      ) : null}
      {draft.spec ? (
        <Section title="Steps" count={undefined}>
          <DraftNodes draft={draft} outline={draft.outline ?? []} />
        </Section>
      ) : null}
      {draft.goal_file ? (
        <GoalFileDisclosure
          workspaceId={workspaceId}
          draftId={draft.id}
          file={draft.goal_file}
          baseUrl={baseUrl}
        />
      ) : null}
      <Problems draft={draft} />
      {draft.final_text.trim() ? (
        <Section title="What the Architect said">
          <div className="py-2">
            <AgentMessage text={draft.final_text} />
          </div>
        </Section>
      ) : null}
      <Section title="Activity" count={events.data?.length}>
        {events.isError ? (
          <ErrorState message={events.error.message} onRetry={() => void events.refetch()} />
        ) : events.isPending ? (
          <LoadingState rows={3} label="Loading the activity…" />
        ) : events.data.length === 0 ? (
          <EmptyState
            icon={SparklesIcon}
            message="Nothing yet."
            description="The Architect's calls show here as it works."
          />
        ) : (
          <DraftActivity events={events.data} />
        )}
      </Section>
    </div>
  );
}

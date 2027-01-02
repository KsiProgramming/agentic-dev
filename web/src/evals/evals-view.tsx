"use client";

import { ChartLineIcon } from "lucide-react";
import Link from "next/link";

import { RelativeTime } from "@/components/display";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useNow } from "@/runs/use-now";
import { useWorkspaceId } from "@/workspace";

import { useEvals, type EvalSubject } from "./api";
import { CostPerPassingCase, Score } from "./figure";
import { evalHref, formatScoreChange, versionName } from "./format";

const KIND = { template: "Built-in template", workflow: "Workflow" } as const;

function Name({ subject }: { subject: EvalSubject }) {
  return (
    <span className="flex min-w-0 flex-col">
      <Link href={evalHref(subject.kind, subject.id)} className="font-medium hover:underline">
        {subject.name}
      </Link>
      <span className="text-caption text-foreground-secondary">{KIND[subject.kind]}</span>
    </span>
  );
}

function ScoreAndChange({ subject }: { subject: EvalSubject }) {
  const latest = subject.latest!;
  return (
    <span className="flex flex-col">
      <Score value={latest.figures.score} />
      {latest.score_change !== null && latest.score_change !== undefined ? (
        <span className="text-caption text-foreground-secondary">
          {formatScoreChange(latest.score_change)}
        </span>
      ) : null}
    </span>
  );
}

function Passing({ subject }: { subject: EvalSubject }) {
  const { passing, total } = subject.latest!.figures;
  return (
    <span className="tabular-nums">
      {passing} of {total}
    </span>
  );
}

function SubjectRow({ subject, now }: { subject: EvalSubject; now: number }) {
  const { latest } = subject;
  return (
    <TableRow data-eval={`${subject.kind}:${subject.id}`}>
      <TableCell className="whitespace-normal">
        <Name subject={subject} />
      </TableCell>
      {latest ? (
        <>
          <TableCell className="text-foreground-secondary">{versionName(latest)}</TableCell>
          <TableCell>
            <ScoreAndChange subject={subject} />
          </TableCell>
          <TableCell>
            <Passing subject={subject} />
          </TableCell>
          <TableCell className="text-foreground-secondary">
            <CostPerPassingCase figures={latest.figures} focusable={false} />
          </TableCell>
          <TableCell className="text-foreground-secondary">
            <RelativeTime iso={latest.evaluated_at} now={now} focusable={false} />
          </TableCell>
        </>
      ) : (
        <TableCell colSpan={5} className="text-foreground-secondary">
          Not evaluated
        </TableCell>
      )}
    </TableRow>
  );
}

function SubjectCard({ subject, now }: { subject: EvalSubject; now: number }) {
  const { latest } = subject;
  return (
    <Card size="sm" data-eval={`${subject.kind}:${subject.id}`} className="gap-1.5 px-3">
      <Name subject={subject} />
      {latest ? (
        <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-caption">
          <dt className="text-muted-foreground">Latest</dt>
          <dd className="text-foreground-secondary">{versionName(latest)}</dd>
          <dt className="text-muted-foreground">Score</dt>
          <dd>
            <ScoreAndChange subject={subject} />
          </dd>
          <dt className="text-muted-foreground">Passing</dt>
          <dd>
            <Passing subject={subject} />
          </dd>
          <dt className="text-muted-foreground">Cost per passing case</dt>
          <dd className="text-foreground-secondary">
            <CostPerPassingCase figures={latest.figures} focusable={false} />
          </dd>
          <dt className="text-muted-foreground">Evaluated</dt>
          <dd className="text-foreground-secondary">
            <RelativeTime iso={latest.evaluated_at} now={now} focusable={false} />
          </dd>
        </dl>
      ) : (
        <p className="text-caption text-foreground-secondary">Not evaluated</p>
      )}
    </Card>
  );
}

/**
 * Score and cost per passing case (17.4): the built-in templates with recordings and the
 * workspace's workflows with golden cases, each at its latest version. A table from `md`, cards
 * below.
 */
export function EvalsView({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const evals = useEvals(workspaceId, baseUrl);
  const items = evals.data ?? [];
  const now = useNow(60_000, items.length > 0);

  return (
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title="Evals"
        description="How well each template and workflow does on its golden cases, and what a good result costs."
      />
      {evals.isPending ? (
        <LoadingState rows={4} label="Loading evals…" />
      ) : evals.isError ? (
        <ErrorState message={evals.error.message} onRetry={() => void evals.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={ChartLineIcon}
          message="No golden cases yet."
          description="A golden case is a repo at a fixed commit and what a good run on it produces. Add one to a workflow, then evaluate a version to see it here."
          action={
            <Link href="/workflows" className={buttonVariants()}>
              Open Workflows
            </Link>
          }
        />
      ) : (
        <>
          <div className="hidden md:block">
            <Table aria-label="Evals">
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Latest</TableHead>
                  <TableHead>Score</TableHead>
                  <TableHead>Passing</TableHead>
                  <TableHead>Cost per passing case</TableHead>
                  <TableHead>Evaluated</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((subject) => (
                  <SubjectRow key={`${subject.kind}:${subject.id}`} subject={subject} now={now} />
                ))}
              </TableBody>
            </Table>
          </div>
          <ul aria-label="Evals" className="flex flex-col gap-2 md:hidden">
            {items.map((subject) => (
              <li key={`${subject.kind}:${subject.id}`}>
                <SubjectCard subject={subject} now={now} />
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

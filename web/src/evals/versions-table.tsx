"use client";

import { ChevronDownIcon, ChevronRightIcon, LockIcon } from "lucide-react";
import { Fragment, useId, useState } from "react";

import { IdChip, Money, Percent, RelativeTime } from "@/components/display";
import { StatusBadge } from "@/components/status-badge";
import { Badge } from "@/components/ui/badge";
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
import { gateRecordText } from "@/workflows/gate-result";

import type { EvalCase, EvalKind, EvalVersion } from "./api";
import { CostPerPassingCase, Score } from "./figure";
import { formatCostChange, formatScoreChange, versionName } from "./format";

const RESULT = {
  passed: { status: "succeeded", label: "Passed" },
  failed: { status: "failed", label: "Failed" },
  error: { status: "failed", label: "Not judged" },
} as const;

const FLOOR = { min_judge: "Judge", min_trajectory: "Trajectory" } as const;

const COMPARED = { cases_changed: "Cases changed", rubric_changed: "Rubric changed" } as const;

/** What a reader needs to know before comparing a version's figures. */
function notes(version: EvalVersion): string[] {
  const found: string[] = [];
  if (version.compared === "cases_changed" || version.compared === "rubric_changed") {
    found.push(COMPARED[version.compared]);
  }
  if (version.same_workflow) found.push("Same workflow");
  if (version.figures.not_judged > 0) found.push(`${version.figures.not_judged} not judged`);
  return found;
}

function Change({ text }: { text: string | null }) {
  return text ? <span className="block text-caption text-foreground-secondary">{text}</span> : null;
}

function scoreChange(version: EvalVersion): string | null {
  return version.score_change === null || version.score_change === undefined
    ? null
    : formatScoreChange(version.score_change);
}

function costChange(version: EvalVersion): string | null {
  return version.cost_change === null || version.cost_change === undefined
    ? null
    : formatCostChange(version.cost_change);
}

function Passing({ version }: { version: EvalVersion }) {
  return (
    <span className="tabular-nums">
      {version.figures.passing} of {version.figures.total}
    </span>
  );
}

function CaseRow({ item }: { item: EvalCase }) {
  return (
    <li data-case={item.case} className="flex flex-col gap-1.5 rounded-lg border bg-card p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 font-mono font-medium break-all">{item.case}</span>
        {item.sealed ? (
          <Badge variant="outline">
            <LockIcon aria-hidden="true" data-icon="inline-start" />
            Sealed
          </Badge>
        ) : null}
        <StatusBadge {...RESULT[item.status]} />
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-meta text-foreground-secondary">
        <span>
          Score <Score value={item.score ?? null} />
        </span>
        {item.judge !== null && item.judge !== undefined ? (
          <span>
            Judge <Percent value={item.judge} />
          </span>
        ) : null}
        {item.trajectory !== null && item.trajectory !== undefined ? (
          <span>
            Trajectory <Percent value={item.trajectory} />
          </span>
        ) : null}
        {item.cost_usd !== null && item.cost_usd !== undefined ? (
          <span>
            Cost of a run{" "}
            <Money
              usd={item.cost_usd}
              atLeast={item.cost_partial}
              caveat={item.cost_partial ? "Some run had no price, so this is a lower bound" : null}
            />
          </span>
        ) : null}
        {item.runs && item.runs.length > 0 ? (
          <span className="flex flex-wrap items-center gap-1.5">
            {item.runs.length === 1 ? "Run" : `${item.runs.length} runs`}
            {item.runs.map((run, i) =>
              run.run_id ? (
                <IdChip key={run.run_id} id={run.run_id} label="run" href={`/runs/${run.run_id}`} />
              ) : (
                <span key={i}>not kept</span>
              ),
            )}
          </span>
        ) : null}
      </div>
      {item.unmet && item.unmet.length > 0 ? (
        <ul aria-label="Floors not reached" className="text-meta">
          {item.unmet.map((floor) => (
            <li key={floor.check}>
              {FLOOR[floor.check]} <Percent value={floor.score} />, under its floor of{" "}
              <Percent value={floor.floor} />
            </li>
          ))}
        </ul>
      ) : null}
      {item.accepted ? (
        <p className="text-meta break-words">Accepted as worse: {item.accepted}</p>
      ) : null}
    </li>
  );
}

function Details({ version, id }: { version: EvalVersion; id: string }) {
  return (
    <div id={id} className="flex min-w-0 flex-col gap-2 whitespace-normal">
      {version.publications?.map((publication) => (
        <p key={`${publication.target}-${publication.at}`} className="text-meta break-words">
          {publication.target === "composite" ? "Published" : "Offered as a template"}:{" "}
          {gateRecordText(publication)}
        </p>
      ))}
      {version.figures.judge_cost_usd !== null ? (
        <p className="text-meta text-foreground-secondary">
          The judge cost <Money usd={version.figures.judge_cost_usd} />, not counted above.
        </p>
      ) : null}
      <ul aria-label={`Cases of ${versionName(version)}`} className="flex flex-col gap-2">
        {version.cases.map((item) => (
          <CaseRow key={item.case} item={item} />
        ))}
      </ul>
    </div>
  );
}

function Toggle({
  version,
  open,
  controls,
  onToggle,
}: {
  version: EvalVersion;
  open: boolean;
  controls: string;
  onToggle: () => void;
}) {
  const Icon = open ? ChevronDownIcon : ChevronRightIcon;
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={open ? controls : undefined}
      onClick={onToggle}
      className="flex items-center gap-1.5 rounded-sm text-left font-medium outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/50"
    >
      <Icon aria-hidden="true" className="size-4 shrink-0" />
      {versionName(version)}
    </button>
  );
}

/**
 * The versions of one subject (17.4), the newest first: a table from `md`, cards below. Each
 * opens to its cases.
 */
export function VersionsTable({ versions, kind }: { versions: EvalVersion[]; kind: EvalKind }) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const id = useId();
  const now = useNow(60_000, true);
  const newest = [...versions].reverse();
  const toggle = (key: string) =>
    setOpen((before) => {
      const next = new Set(before);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  const when = (version: EvalVersion) =>
    kind === "workflow" ? (
      <RelativeTime iso={version.evaluated_at} now={now} focusable={false} />
    ) : version.commit ? (
      <IdChip id={version.commit} label="commit" />
    ) : (
      "—"
    );
  const whenLabel = kind === "workflow" ? "Evaluated" : "Commit";

  return (
    <>
      <div className="hidden md:block">
        <Table aria-label="Versions" scrollLabel="Versions table">
          <TableHeader>
            <TableRow>
              <TableHead>{kind === "workflow" ? "Version" : "Recorded"}</TableHead>
              <TableHead>Passing</TableHead>
              <TableHead>Score</TableHead>
              <TableHead>Cost per passing case</TableHead>
              <TableHead>Judge</TableHead>
              <TableHead>Trajectory</TableHead>
              <TableHead>{whenLabel}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {newest.map((version) => {
              const expanded = open.has(version.key);
              const details = `${id}-row-${version.key}`;
              return (
                <Fragment key={version.key}>
                  <TableRow data-version={version.key}>
                    <TableCell>
                      <Toggle
                        version={version}
                        open={expanded}
                        controls={details}
                        onToggle={() => toggle(version.key)}
                      />
                      {notes(version).map((note) => (
                        <span
                          key={note}
                          className="block pl-5.5 text-caption text-foreground-secondary"
                        >
                          {note}
                        </span>
                      ))}
                    </TableCell>
                    <TableCell>
                      <Passing version={version} />
                    </TableCell>
                    <TableCell>
                      <Score value={version.figures.score} />
                      <Change text={scoreChange(version)} />
                    </TableCell>
                    <TableCell>
                      <CostPerPassingCase figures={version.figures} />
                      <Change text={costChange(version)} />
                    </TableCell>
                    <TableCell>
                      <Score value={version.figures.judge} />
                    </TableCell>
                    <TableCell>
                      <Score value={version.figures.trajectory} />
                    </TableCell>
                    <TableCell className="text-foreground-secondary">{when(version)}</TableCell>
                  </TableRow>
                  {expanded ? (
                    <TableRow>
                      <TableCell colSpan={7} className="bg-surface-subtle">
                        <Details version={version} id={details} />
                      </TableCell>
                    </TableRow>
                  ) : null}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      </div>
      <ul aria-label="Versions" className="flex flex-col gap-2 md:hidden">
        {newest.map((version) => {
          const expanded = open.has(version.key);
          const details = `${id}-card-${version.key}`;
          return (
            <li key={version.key}>
              <Card size="sm" data-version={version.key} className="gap-2 px-3">
                <Toggle
                  version={version}
                  open={expanded}
                  controls={details}
                  onToggle={() => toggle(version.key)}
                />
                {notes(version).length > 0 ? (
                  <p className="text-caption text-foreground-secondary">
                    {notes(version).join(" · ")}
                  </p>
                ) : null}
                <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-caption">
                  <dt className="text-muted-foreground">Passing</dt>
                  <dd>
                    <Passing version={version} />
                  </dd>
                  <dt className="text-muted-foreground">Score</dt>
                  <dd>
                    <Score value={version.figures.score} />
                    <Change text={scoreChange(version)} />
                  </dd>
                  <dt className="text-muted-foreground">Cost per passing case</dt>
                  <dd>
                    <CostPerPassingCase figures={version.figures} />
                    <Change text={costChange(version)} />
                  </dd>
                  <dt className="text-muted-foreground">Judge</dt>
                  <dd>
                    <Score value={version.figures.judge} />
                  </dd>
                  <dt className="text-muted-foreground">Trajectory</dt>
                  <dd>
                    <Score value={version.figures.trajectory} />
                  </dd>
                  <dt className="text-muted-foreground">{whenLabel}</dt>
                  <dd className="text-foreground-secondary">{when(version)}</dd>
                </dl>
                {expanded ? <Details version={version} id={details} /> : null}
              </Card>
            </li>
          );
        })}
      </ul>
    </>
  );
}

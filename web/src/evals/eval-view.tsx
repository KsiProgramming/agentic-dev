"use client";

import { ChartLineIcon } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { StatStrip, StatTile } from "@/components/display";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { TrendChart, type TrendPoint } from "@/components/trend-chart";
import { buttonVariants } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { formatPercent, formatUsd } from "@/runs/cost";
import { PROVIDER_NAMES } from "@/runs/provider-label";
import { useWorkspaceId } from "@/workspace";

import {
  useEvalDetail,
  type EvalDetail,
  type EvalKind,
  type EvalProvider,
  type EvalVersion,
} from "./api";
import { CostPerPassingCase, Score } from "./figure";
import { costCaveat, formatCostChange, formatScoreChange, versionName } from "./format";
import { VersionsTable } from "./versions-table";

function points(
  versions: EvalVersion[],
  value: (version: EvalVersion) => number | null,
): TrendPoint[] {
  return versions.map((version, i) => ({
    label: versionName(version),
    value: value(version),
    // A case that was not judged leaves the two figures over different cases.
    joined:
      version.compared === "same" &&
      version.figures.not_judged === 0 &&
      versions[i - 1]?.figures.not_judged === 0,
  }));
}

/** The cost's points: no line to or from a lower bound, which says nothing of the change. */
function costPoints(versions: EvalVersion[]): TrendPoint[] {
  return points(versions, (v) => v.figures.cost_per_passing_case).map((point, i) => ({
    ...point,
    atLeast: versions[i].figures.cost_partial,
    joined:
      point.joined && !versions[i].figures.cost_partial && !versions[i - 1]?.figures.cost_partial,
  }));
}

function Latest({ version }: { version: EvalVersion }) {
  const { figures } = version;
  return (
    <StatStrip columns={4} label={`Latest: ${versionName(version)}`}>
      <StatTile
        label="Score"
        value={<Score value={figures.score} testId="latest-score" />}
        secondary={
          version.score_change === null || version.score_change === undefined
            ? versionName(version)
            : `${formatScoreChange(version.score_change)} vs before`
        }
      />
      <StatTile
        label="Passing"
        value={`${figures.passing} of ${figures.total}`}
        secondary={figures.not_judged > 0 ? `${figures.not_judged} not judged` : "cases"}
      />
      <StatTile
        label="Cost per passing case"
        value={<CostPerPassingCase figures={figures} testId="latest-cost" />}
        secondary={
          figures.cost_per_passing_case === null
            ? (costCaveat(figures) ?? undefined)
            : version.cost_change === null || version.cost_change === undefined
              ? "Failed cases included"
              : `${formatCostChange(version.cost_change)} vs before`
        }
      />
      <StatTile
        label="Judge"
        value={<Score value={figures.judge} />}
        secondary="Not in the score"
      />
    </StatStrip>
  );
}

function ProviderChoice({
  detail,
  onChange,
}: {
  detail: EvalDetail;
  onChange: (provider: EvalProvider) => void;
}) {
  const id = useId();
  if (detail.providers.length < 2 || !detail.provider) return null;
  return (
    <div className="flex items-center gap-2">
      <label htmlFor={id} className="text-meta text-foreground-secondary">
        Provider
      </label>
      <NativeSelect
        id={id}
        value={detail.provider}
        onChange={(e) => onChange(e.target.value as EvalProvider)}
      >
        {detail.providers.map((provider) => (
          <NativeSelectOption key={provider} value={provider}>
            {PROVIDER_NAMES[provider]}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </div>
  );
}

/** Score and cost per passing case of one workflow or built-in template, version by version. */
export function EvalView({
  kind,
  id,
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  kind: EvalKind;
  id: string;
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const [provider, setProvider] = useState<EvalProvider | null>(null);
  const evals = useEvalDetail(workspaceId, kind, id, provider, baseUrl);
  const detail = evals.data;
  const latest = detail?.versions.at(-1);
  const builder = kind === "workflow" ? `/workflows/${encodeURIComponent(id)}` : null;

  return (
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title={detail?.name ?? id}
        description={
          kind === "workflow"
            ? "Score and cost per passing case on this workflow's golden cases, version by version."
            : "Score and cost per passing case of this built-in template, recording by recording."
        }
        actions={
          <>
            {detail ? <ProviderChoice detail={detail} onChange={setProvider} /> : null}
            {builder ? (
              <Link href={builder} className={buttonVariants({ variant: "outline" })}>
                Open in builder
              </Link>
            ) : null}
          </>
        }
      />
      {evals.isPending ? (
        <LoadingState rows={4} label="Loading evals…" />
      ) : evals.isError ? (
        <ErrorState message={evals.error.message} onRetry={() => void evals.refetch()} />
      ) : !detail || !latest ? (
        <EmptyState
          icon={ChartLineIcon}
          message="Not evaluated yet."
          description="Evaluate a version on its golden cases, from the builder's publish dialog, to see its score here."
          action={
            builder ? (
              <Link href={builder} className={buttonVariants()}>
                Open in builder
              </Link>
            ) : undefined
          }
        />
      ) : (
        <>
          <Latest version={latest} />
          <div className="grid gap-4 lg:grid-cols-2">
            <TrendChart
              title="Score"
              max={1}
              format={(value) => formatPercent(value)}
              points={points(detail.versions, (v) => v.figures.score)}
            />
            <TrendChart
              title="Cost per passing case"
              format={formatUsd}
              points={costPoints(detail.versions)}
            />
          </div>
          {/* A new provider's versions start closed. */}
          <VersionsTable key={detail.provider} versions={detail.versions} kind={detail.kind} />
        </>
      )}
    </div>
  );
}

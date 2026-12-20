"use client";

import { ActivityIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Duration, Money, WaitingTime } from "@/components/display";
import { EmptyState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { kindLabel } from "../graph/node-kinds";
import { allSpecNodes, type NodeKind, type WorkflowSpec } from "../graph/spec-graph";
import { stepUsage } from "../timeline";
import type { ReceivedRunEvent } from "../types";
import { RawEvents } from "./raw-events";
import { stepBadge } from "./step-status";
import type { StepEntry, StepRow } from "./step-entries";
import { StepInput, type RunContextView } from "./step-input";
import { elapsedMs } from "./step-list";
import { childRows, StepOutput } from "./step-output";
import { StepUsage } from "./step-usage";
import { TurnsRail } from "./step-view";

/** The `max_iterations` of the features loop `id` in `spec` (13.10); null for any other node. */
export function featuresCap(spec: WorkflowSpec | null, id: string): number | null {
  const node = spec ? allSpecNodes(spec).find((n) => n.id === id) : undefined;
  return node?.type === "loop" && node.features ? node.max_iterations : null;
}

export type StepTab = "output" | "activity" | "input" | "usage" | "events";

export const STEP_TABS: readonly StepTab[] = ["output", "activity", "input", "usage", "events"];

const LABELS: Record<StepTab, string> = {
  output: "Output",
  activity: "Activity",
  input: "Input",
  usage: "Usage",
  events: "Events",
};

/** The selected step: its name, status, time and cost, then its Output, Activity, Input, Usage
 * and Events. */
export function StepPanel({
  runId,
  baseUrl,
  row,
  kind,
  entries,
  spec,
  runInput,
  runContext = null,
  first,
  events,
  now,
  tab,
  onTab,
  onSelect,
  extra,
  actions,
  turnSeq = null,
}: {
  runId: string;
  baseUrl?: string;
  row: StepRow;
  kind: NodeKind;
  entries: StepEntry[];
  spec: WorkflowSpec | null;
  runInput: string | null;
  runContext?: RunContextView | null;
  first: boolean;
  events: ReceivedRunEvent[];
  now: number;
  tab: StepTab;
  onTab: (tab: StepTab) => void;
  onSelect: (key: string) => void;
  extra?: ReactNode;
  /** Actions on the step, at the end of its header ("Rerun from here", 12.4). */
  actions?: ReactNode;
  /** A turn to mark on the Activity tab (`?turn=<seq>`, 14.4). */
  turnSeq?: number | null;
}) {
  const { step } = row;
  const usage = stepUsage(step);
  const ms = elapsedMs(step.startedAt, step.endedAt, now);
  const badge = stepBadge(step.status, step.pausedNow);
  const children = childRows(entries, row);
  const passCap = featuresCap(spec, step.id);
  return (
    <section
      aria-labelledby="step-panel-title"
      data-testid="step-panel"
      data-key={row.key}
      className="flex min-w-0 flex-col overflow-hidden rounded-lg border bg-card"
    >
      <header className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b bg-surface-subtle px-4 py-3">
        <h2 id="step-panel-title" className="min-w-0 truncate font-mono text-section font-semibold">
          {row.name}
        </h2>
        <StatusBadge status={badge.status} label={badge.label} />
        <span className="text-meta text-foreground-secondary">
          {kindLabel(kind)}
          {row.name !== step.id ? (
            <>
              {" "}
              <span className="font-mono">{step.id}</span>
            </>
          ) : null}
        </span>
        <span className="ml-auto flex items-center gap-3 text-meta text-foreground-secondary">
          {step.gate ? (
            <WaitingTime ms={ms} live={step.status === "waiting"} />
          ) : (
            <Duration ms={ms} />
          )}
          {usage ? <Money usage={usage} /> : null}
        </span>
        {actions}
      </header>
      <Tabs value={tab} onValueChange={(next) => onTab(next as StepTab)} className="gap-0">
        <TabsList aria-label="Step views" className="px-4">
          {STEP_TABS.map((t) => (
            <TabsTrigger key={t} value={t}>
              {LABELS[t]}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="output" className="p-4">
          <StepOutput
            runId={runId}
            baseUrl={baseUrl}
            step={step}
            row={row}
            kind={kind}
            entries={entries}
            extra={extra}
            now={now}
            passCap={passCap}
            onSelect={onSelect}
          />
        </TabsContent>
        <TabsContent value="activity" className="p-4">
          {step.turns.length > 0 ? (
            <TurnsRail step={step} turnSeq={turnSeq} />
          ) : (
            <EmptyState icon={ActivityIcon} message="This step made no tool calls." />
          )}
        </TabsContent>
        <TabsContent value="input" className="p-4">
          <StepInput
            runId={runId}
            baseUrl={baseUrl}
            row={row}
            spec={spec}
            runInput={runInput}
            runContext={runContext}
            first={first}
          />
        </TabsContent>
        <TabsContent value="usage" className="p-4">
          <StepUsage step={step} items={children} />
        </TabsContent>
        <TabsContent value="events" className="p-4">
          <RawEvents key={step.id} events={events} node={step.id} />
        </TabsContent>
      </Tabs>
    </section>
  );
}

"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownIcon,
  CirclePauseIcon,
  FilesIcon,
  ListTreeIcon,
  NetworkIcon,
  RadioIcon,
} from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { useConsoleWaiting } from "@/components/shell/attention";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import type { RunStatus } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { ArtifactsView } from "../artifacts/artifacts-view";
import { pendingGate, type PendingGate } from "../gates";
import { RunMap } from "../graph/run-map";
import { allSpecNodes, type NodeKind } from "../graph/spec-graph";
import { displayStatus } from "../status";
import { badgeStatus, isPaused, runTimes, statusLabel, wallClockLine } from "../summaries";
import { usageOfRun } from "../cost";
import { withCalls } from "../calls";
import { specParents } from "../spec-parents";
import {
  buildTimeline,
  clockAt,
  stepsUsage,
  type OrchestratorTask,
  type Step,
  type Timeline,
} from "../timeline";
import type { ReceivedRunEvent, StreamStatus } from "../types";
import { PHONE, useMediaQuery } from "@/lib/use-media-query";
import { useFollowScroll } from "../use-follow-scroll";
import { useNow } from "../use-now";
import { runDetailKey, useRunDetail, type RunDetail } from "../use-run-detail";
import type { RunContextView } from "./step-input";
import { useRunEvents } from "../use-run-events";
import { currentActivity } from "./activity";
import { ActivityLine } from "./activity-line";
import { ApprovalDock, DOCK_ID } from "./approval-dock";
import { QueuedState } from "./queued-state";
import { canRerun, RerunButton } from "../rerun";
import { CancelRunButton } from "./cancel-run-button";
import { ProviderFallbackNote } from "./provider-fallback-note";
import { runRecordResult } from "../run-record";
import { RunBanner, type BannerState } from "./run-banner";
import { RunRecordOutcome } from "./run-record-outcome";
import { RunSandboxLine } from "./run-sandbox-line";
import { RunQuestionsSheet, anchorQuestion } from "../questions/ask-sheet";
import { RunHeader, type HeaderFacts } from "./run-header";
import { RunRating } from "./run-rating";
import { SaveCaseButton } from "./save-case";
import { stepsProgress } from "./run-stats";
import { RunTiles } from "./run-tiles";
import { adaptationRows } from "../adaptation";
import { AdaptationHistory } from "./adaptation-card";
import { CarriedSteps, carriedSteps, lastTopLevelStep, StepRerunAction } from "./rerun-from-step";
import {
  defaultEntry,
  failingEntry,
  findLinkedEntry,
  stepEntries,
  stepRows,
  type StepRow,
} from "./step-entries";
import { guessKind, StepList } from "./step-list";
import { STEP_TABS, StepPanel, type StepTab } from "./step-panel";

type View = "list" | "graph" | "artifacts";

/** From 1280 px the step list and the selected step sit side by side. */
const XL_UP = "(min-width: 1280px)";
const PANEL_ID = "step-panel";

/** The run console. Retry reconnects by mounting a fresh event stream. */
export function RunConsole({ runId, baseUrl }: { runId: string; baseUrl?: string }) {
  const [attempt, setAttempt] = useState(0);
  return (
    <Console
      key={attempt}
      runId={runId}
      baseUrl={baseUrl}
      onRetry={() => setAttempt((n) => n + 1)}
    />
  );
}

/** What the header says: from the event stream once it has events, from the summary before. */
export function headerFacts(
  stream: StreamStatus,
  events: ReceivedRunEvent[],
  gate: PendingGate | null,
  run: RunDetail | null | undefined,
  timeline: Timeline,
  prUrl: string | null,
  now: number,
): HeaderFacts {
  const shown =
    run && events.length === 0 && (stream === "connecting" || stream === "live")
      ? { status: badgeStatus(run.status), label: statusLabel(run.status, isPaused(run)) }
      : displayStatus(stream, gate !== null, gate?.breaker != null);
  // A run whose gate expired is cancelled, worded "Expired" (in Cancelled's grey).
  const status =
    shown.status === "cancelled" && (timeline.expired || run?.expired)
      ? { ...shown, label: "Expired" }
      : shown;
  const startedAt = timeline.startedAt ?? run?.started_at ?? null;
  const endedAt = timeline.endedAt ?? run?.finished_at ?? null;
  // Active and waiting time from the events once the run's start is among them, the summary's
  // before; the wall clock only for the start time's tooltip.
  const times =
    timeline.startedAt !== null
      ? clockAt(timeline.clock, now)
      : run
        ? runTimes(run, now)
        : { activeMs: null, waitingMs: 0 };
  const live = endedAt === null && startedAt !== null;
  const wallMs =
    startedAt === null
      ? null
      : Math.max(0, (endedAt ? Date.parse(endedAt) : now) - Date.parse(startedAt));
  return {
    status,
    workflowName: run?.workflow.name ?? timeline.workflowName,
    startedAt,
    activeMs: times.activeMs,
    waitingMs: times.waitingMs,
    waitingLive: events.length > 0 ? gate !== null : run?.status === "waiting",
    wallClock: wallClockLine(wallMs, live),
    prUrl: prUrl ?? run?.pr_url ?? null,
    // Added up live from the events; the summary's totals until they arrive.
    usage: stepsUsage(timeline.steps) ?? (run?.usage.input_tokens ? usageOfRun(run.usage) : null),
  };
}

/** A stopped run of a stored workflow on a repository can be made into a golden case (17.3);
 * an evaluation's own run cannot. */
function canSaveCase(run: RunDetail, status: RunStatus): boolean {
  return (
    status !== "queued" &&
    status !== "running" &&
    run.workflow.version != null &&
    run.repo != null &&
    !run.evaluation
  );
}

/** A run can be cancelled until it has ended. */
function canCancel(status: RunStatus): boolean {
  return status === "queued" || status === "running" || status === "waiting";
}

function lastPullRequest(steps: Step[]): string | null {
  let url: string | null = null;
  const visit = (list: Step[]) => {
    for (const step of list) {
      url = step.prUrl ?? url;
      for (const iteration of step.iterations ?? []) visit(iteration.steps);
      for (const item of step.items ?? []) visit(item.steps);
      for (const branch of step.branches ?? []) visit(branch.steps);
      visit(step.router?.steps ?? []);
    }
  };
  visit(steps);
  return url;
}

/** In the waiting gate's output: the decision is made in the dock at the bottom of the page. */
function WaitingMarker({ paused = false }: { paused?: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-meta" data-testid="waiting-marker">
      <CirclePauseIcon aria-hidden="true" className="size-4 text-status-waiting" />
      <span className="font-medium">
        {paused ? "Paused by a circuit breaker" : "Waiting for approval"}
      </span>
      <Button
        type="button"
        variant="link"
        size="sm"
        onClick={() => document.getElementById(DOCK_ID)?.focus()}
      >
        Go to the decision
      </Button>
    </div>
  );
}

/** The console's place in the URL: the step list, the graph or the run's artifacts, the selected
 * step and its tab. Links from before 11.6 still open: `?tab=graph` is the graph, `?tab=raw` the
 * Events tab. */
function useConsoleParams() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const asked = params.get("tab");
  const named = params.get("view");
  const view: View =
    named === "graph" || asked === "graph" ? "graph" : named === "artifacts" ? "artifacts" : "list";
  const tab: StepTab =
    asked === "raw" ? "events" : (STEP_TABS.find((t) => t === asked) ?? "output");
  const step = params.get("step");
  const turnParam = params.get("turn");
  const turn = turnParam && /^\d+$/.test(turnParam) ? Number(turnParam) : null;
  // "Ask about this run" (14.4): `?ask=1`, with the lines a question is about as `path` and
  // `lines=4-9`.
  const ask = params.get("ask") === "1";
  const path = params.get("path");
  const lines = params.get("lines");
  const anchor = useMemo(() => {
    const m = /^(\d+)-(\d+)$/.exec(lines ?? "");
    if (!path || !m) return null;
    return { path, start_line: Number(m[1]), end_line: Number(m[2]) };
  }, [path, lines]);
  const update = useCallback(
    (changes: Record<string, string | null>) => {
      const query = new URLSearchParams(params);
      const old = query.get("tab");
      if (old === "graph") query.set("view", "graph");
      if (old === "raw") query.set("tab", "events");
      if (old === "graph" || old === "timeline") query.delete("tab");
      for (const [key, value] of Object.entries(changes)) {
        if (value === null) query.delete(key);
        else query.set(key, value);
      }
      const search = query.toString();
      router.replace(search ? `${pathname}?${search}` : pathname, { scroll: false });
    },
    [params, pathname, router],
  );
  return { view, tab, step, turn, ask, anchor, update };
}

/** Why the run failed, from its `run_failed` event, before the summary has it. */
function runFailure(events: ReceivedRunEvent[]): string | null {
  const error = events.findLast((e) => e.type === "run_failed")?.payload?.error;
  return typeof error === "string" && error ? error : null;
}

/** The step a click on graph node `nodeId` shows: the run of it that needs attention first. */
function rowForNode(rows: StepRow[], nodeId: string): StepRow | null {
  const runs = rows.filter((r) => r.step.id === nodeId);
  for (const status of ["failed", "waiting", "running", "cancelled"] as const) {
    const found = runs.find((r) => r.step.status === status);
    if (found) return found;
  }
  return runs.at(-1) ?? null;
}

/** Shows the selected step: beside the list from 1280 px, below it under that, so it is
 * scrolled to. */
function revealPanel(focus: boolean) {
  setTimeout(() => {
    const panel = document.getElementById(PANEL_ID);
    if (!panel) return;
    if (!window.matchMedia?.(XL_UP).matches) panel.scrollIntoView?.({ block: "start" });
    if (focus) panel.focus({ preventScroll: true });
  }, 0);
}

function Console({
  runId,
  baseUrl,
  onRetry,
}: {
  runId: string;
  baseUrl?: string;
  onRetry: () => void;
}) {
  const { events, status } = useRunEvents(runId, baseUrl);
  const detail = useRunDetail(runId, baseUrl);
  const client = useQueryClient();
  // A subflow's called workflow is part of the run (6.5): its steps nest under the subflow.
  const spec = useMemo(
    () => (detail.data ? withCalls(detail.data.spec, detail.data.calls) : null),
    [detail.data],
  );
  // Nested nodes are placed by the spec once it loaded (4.6): their tags alone are ambiguous.
  const parents = useMemo(() => (spec ? specParents(spec.root) : null), [spec]);
  const timeline = useMemo(() => buildTimeline(events, parents), [events, parents]);
  const entries = useMemo(() => stepEntries(timeline.steps), [timeline]);
  const rows = useMemo(() => stepRows(entries), [entries]);
  const gate = status === "live" ? pendingGate(events) : null;
  const prUrl = lastPullRequest(timeline.steps);
  const written = events.filter((e) => e.type === "artifact_written").length;
  const live = status === "connecting" || status === "live";
  const now = useNow(1000, live);
  const follow = useFollowScroll(events.length, status === "live");
  const { view, tab, step: asked, turn, ask, anchor, update } = useConsoleParams();
  useConsoleWaiting(gate !== null, gate?.breaker != null);

  // The summary (repo, PR, failure reason) moves on with the run: fetch it again when it does.
  useEffect(() => {
    void client.invalidateQueries({ queryKey: runDetailKey(runId) });
  }, [client, runId, status, gate?.nodeId, prUrl]);

  const kinds = useMemo(
    () => new Map<string, NodeKind>(spec ? allSpecNodes(spec).map((n) => [n.id, n.type]) : []),
    [spec],
  );
  const kindOf = useCallback((nodeId: string) => kinds.get(nodeId) ?? null, [kinds]);

  // On a phone the selected step opens as a full-height sheet over the list
  // (design-language.md → Mobile); from 768 px it is beside or below the list.
  const phone = useMediaQuery(PHONE);
  // A link to a step (`?step=`) opens on that step on a phone too, not on the list. The sheet
  // only renders once the run's steps are loaded, on the client, so this never hydrates.
  const [sheetOpen, setSheetOpen] = useState(
    () => asked !== null && typeof window !== "undefined" && !!window.matchMedia?.(PHONE).matches,
  );
  // An answer's turn link (`?turn=`, 14.4) opens its step on a phone as well. Adjusting state
  // while rendering, not in an effect, so it opens with the navigation.
  const [seenTurn, setSeenTurn] = useState(turn);
  if (turn !== seenTurn) {
    setSeenTurn(turn);
    if (turn !== null && phone) setSheetOpen(true);
  }
  const showStep = useCallback(
    (focus: boolean) => {
      if (window.matchMedia?.(PHONE).matches) setSheetOpen(true);
      else revealPanel(focus);
    },
    [setSheetOpen],
  );
  const select = useCallback(
    (key: string) => {
      update({ step: key });
      showStep(false);
    },
    [update, showStep],
  );
  const openNode = useCallback(
    (nodeId: string) => {
      const row = rowForNode(rows, nodeId);
      if (row) select(row.key);
    },
    [rows, select],
  );

  const openTask = useCallback(
    (task: OrchestratorTask) => {
      // A task's first step: its worker, or the first step of its sequence.
      const row = rows.find((r) => r.task === task);
      if (row) select(row.key);
    },
    [rows, select],
  );

  if (status === "not_found" || detail.data === null) {
    // Every page has one heading, a missing run too.
    return (
      <section className="flex flex-col gap-6">
        <PageHeader title="Run" />
        <ErrorState message="Run not found." />
      </section>
    );
  }

  const run = detail.data;
  const facts = headerFacts(status, events, gate, run, timeline, prUrl, now);
  const activity = status === "live" && !gate ? currentActivity(timeline) : null;
  // The step the URL names; else the running one while live (followed as the run moves), the
  // waiting gate, the failing step or the last agent's answer.
  const selected = findLinkedEntry(entries, asked, turn) ?? defaultEntry(entries, live);
  const kind = selected ? (kindOf(selected.step.id) ?? guessKind(selected.step)) : null;
  // An ended run can be rerun from one of its top-level steps (12.4).
  const ended = canRerun(facts.status.status) && !live;
  const stepActions =
    selected && ended ? (
      <StepRerunAction
        runId={runId}
        spec={spec}
        nodeId={selected.step.id}
        endedHere={
          lastTopLevelStep(
            spec,
            rows.map((r) => r.step.id),
          ) === selected.step.id
        }
        baseUrl={baseUrl}
      />
    ) : null;
  const rerunFrom = run?.rerun_from ?? null;
  const carried = rerunFrom ? carriedSteps(events) : [];

  let banner: BannerState | null = null;
  if (facts.status.status === "failed") {
    const failing = failingEntry(entries);
    banner = {
      kind: "failed",
      step: failing,
      reason:
        failing?.step.error ??
        run?.failure_reason ??
        runFailure(events) ??
        "The run failed for a reason it did not log.",
    };
  } else if (gate?.waitFor) {
    banner = { kind: "answers", gate, runId, waitingMs: run ? runTimes(run, now).waitingMs : 0 };
  } else if (gate?.breaker) {
    const stepRow = rows.find((r) => r.step.id === gate.nodeId) ?? null;
    banner = { kind: "paused", gate, runId, step: stepRow };
  } else if (gate) {
    banner = { kind: "waiting", gate, runId };
  } else if (facts.status.label === "Expired") {
    // Why an expired run ended; a user's cancel needs no explanation.
    banner = {
      kind: "expired",
      reason: timeline.cancelReason ?? run?.cancel_reason ?? "Approval expired",
    };
  }

  const record = timeline.runRecord ?? runRecordResult(run?.run_record);
  if (!banner && record?.status === "failed" && ended) {
    banner = { kind: "record_failed", code: record.code, message: record.message };
  }

  return (
    <section className="flex flex-col gap-6">
      <RunHeader
        runId={runId}
        run={run}
        facts={facts}
        now={now}
        events={events}
        onAsk={run ? () => update({ ask: "1" }) : undefined}
        actions={
          <>
            {run && spec && canSaveCase(run, facts.status.status) ? (
              <SaveCaseButton
                workspaceId={run.workspace_id}
                workflowId={run.workflow.id}
                runId={runId}
                gates={allSpecNodes(spec)
                  .filter((n) => n.type === "gate")
                  .map((n) => n.id)}
              />
            ) : null}
            {canCancel(facts.status.status) ? (
              <CancelRunButton runId={runId} baseUrl={baseUrl} />
            ) : ended ? (
              <>
                {run ? (
                  <RunRating
                    runId={runId}
                    workspaceId={run.workspace_id}
                    rating={run.rating}
                    baseUrl={baseUrl}
                  />
                ) : null}
                <RerunButton runId={runId} status={facts.status.status} baseUrl={baseUrl} />
              </>
            ) : null}
          </>
        }
      />

      <RunTiles
        facts={facts}
        budget={run?.usage.budget_usd ?? null}
        progress={spec ? stepsProgress(spec, timeline.steps) : null}
        createdRepo={rows.find((r) => r.step.createdRepo)?.step.createdRepo ?? null}
        runId={runId}
        written={written}
        baseUrl={baseUrl}
        protectedAttempts={events.filter((e) => e.type === "protected_path_refused").length}
        breakerTrips={events.filter((e) => e.type === "breaker_tripped").length}
        editCounts={run?.edit_counts ?? null}
        editHistoryHref={editHistoryHref(run)}
        noModelCalls={
          (timeline.endedAt ?? run?.finished_at ?? null) !== null &&
          run !== undefined &&
          run.usage.input_tokens + run.usage.output_tokens === 0 &&
          run.usage.cost_complete
        }
      />

      {banner ? (
        <RunBanner
          banner={banner}
          baseUrl={baseUrl}
          onGoToStep={(key) => {
            update({ step: key, tab: null });
            showStep(true);
          }}
        />
      ) : null}
      {record && record.status !== "failed" && !rows.some((r) => r.step.runRecord) ? (
        // The record's result when no step carries it (14.5): the run's own line.
        <RunRecordOutcome result={record} />
      ) : null}

      <AdaptationHistory rows={adaptationRows(events)} revision={run?.spec_revision} />

      {timeline.providerFallback ? (
        <ProviderFallbackNote nodes={timeline.providerFallback} />
      ) : null}

      {/* An API from before 12.3 sends no `sandbox`. */}
      {run?.sandbox ? (
        <RunSandboxLine runId={runId} sandbox={run.sandbox} baseUrl={baseUrl} />
      ) : null}

      {status === "error" ? (
        <ErrorState message="Lost the connection to the event stream." onRetry={onRetry} />
      ) : null}

      {/* The map reads left to right, so it gets the wider pane; the list and artifacts the
          narrower one. */}
      <div
        className={cn(
          "flex min-w-0 flex-col gap-6 xl:grid xl:items-start",
          view === "graph"
            ? "xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]"
            : "xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]",
        )}
      >
        <Tabs
          value={view}
          onValueChange={(next) => update({ view: next === "list" ? null : next })}
          // A pane: bordered like the step panel, its tab row the header (design-language.md).
          className="min-w-0 gap-0 overflow-hidden rounded-lg border bg-card"
        >
          <TabsList aria-label="Run views" className="bg-surface-subtle px-4">
            <TabsTrigger value="list">
              <ListTreeIcon aria-hidden="true" />
              Steps
            </TabsTrigger>
            <TabsTrigger value="graph">
              <NetworkIcon aria-hidden="true" />
              Graph
            </TabsTrigger>
            <TabsTrigger value="artifacts">
              <FilesIcon aria-hidden="true" />
              Artifacts
            </TabsTrigger>
          </TabsList>

          <TabsContent value="list" className="p-2">
            {rerunFrom ? <CarriedSteps from={rerunFrom.run_id} steps={carried} /> : null}
            {entries.length === 0 ? (
              live ? (
                <QueuedState run={run} now={now} />
              ) : (
                <EmptyState icon={RadioIcon} message="This run ended before its first step." />
              )
            ) : (
              <StepList
                entries={entries}
                selected={selected?.key ?? null}
                now={now}
                kindOf={kindOf}
                onSelect={select}
                footer={activity ? <ActivityLine activity={activity} /> : null}
              />
            )}
          </TabsContent>

          <TabsContent value="graph">
            {spec ? (
              <RunMap
                spec={spec}
                steps={timeline.steps}
                selected={selected?.step.id ?? null}
                selectedTask={selected?.task ?? null}
                onOpen={openNode}
                onOpenTask={openTask}
                now={now}
              />
            ) : detail.isError ? (
              <ErrorState message="Could not load the workflow." onRetry={() => detail.refetch()} />
            ) : (
              <LoadingState label="Loading the workflow…" />
            )}
          </TabsContent>

          <TabsContent value="artifacts" className="p-3">
            <ArtifactsView
              runId={runId}
              written={written}
              live={live}
              now={now}
              onOpenStep={openNode}
              baseUrl={baseUrl}
            />
          </TabsContent>
        </Tabs>

        {selected && kind ? (
          phone ? (
            <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
              <SheetContent side="bottom" className="h-svh gap-0 p-0" aria-describedby={undefined}>
                <SheetHeader>
                  <SheetTitle className="truncate font-mono">{selected.name}</SheetTitle>
                </SheetHeader>
                <div id={PANEL_ID} className="min-h-0 flex-1 overflow-y-auto p-3">
                  <StepPanel
                    runId={runId}
                    baseUrl={baseUrl}
                    row={selected}
                    kind={kind}
                    entries={entries}
                    spec={spec}
                    runInput={run?.input ?? null}
                    runContext={runContext(run)}
                    first={rows[0]?.key === selected.key}
                    events={events}
                    now={now}
                    tab={tab}
                    onTab={(next) => update({ tab: next === "output" ? null : next })}
                    onSelect={select}
                    actions={stepActions}
                    turnSeq={turn}
                    extra={
                      gate &&
                      selected.step.id === gate.nodeId &&
                      selected.step.status === "waiting" ? (
                        <WaitingMarker paused={gate.breaker != null} />
                      ) : null
                    }
                  />
                </div>
              </SheetContent>
            </Sheet>
          ) : (
            <div id={PANEL_ID} tabIndex={-1} className="min-w-0 scroll-mt-16 outline-none">
              <StepPanel
                runId={runId}
                baseUrl={baseUrl}
                row={selected}
                kind={kind}
                entries={entries}
                spec={spec}
                runInput={run?.input ?? null}
                runContext={runContext(run)}
                first={rows[0]?.key === selected.key}
                events={events}
                now={now}
                tab={tab}
                onTab={(next) => update({ tab: next === "output" ? null : next })}
                onSelect={select}
                actions={stepActions}
                turnSeq={turn}
                extra={
                  gate && selected.step.id === gate.nodeId && selected.step.status === "waiting" ? (
                    <WaitingMarker paused={gate.breaker != null} />
                  ) : null
                }
              />
            </div>
          )
        ) : null}
      </div>

      {/* Announced once when a gate starts waiting; the dock itself never takes focus. */}
      <div aria-live="polite" className="sr-only">
        {gate
          ? gate.breaker || gate.adaptation
            ? gate.title
            : `Approval needed: ${gate.title}`
          : ""}
      </div>
      {gate && !gate.waitFor ? (
        <ApprovalDock
          key={`${gate.nodeId}:${gate.adaptation?.adaptationId ?? ""}`}
          runId={runId}
          gate={gate}
          baseUrl={baseUrl}
        />
      ) : null}

      {follow.behind ? (
        <div className="pointer-events-none fixed inset-x-0 bottom-[calc(var(--dock-height,0px)+1.5rem)] z-40 flex justify-center">
          <Button
            type="button"
            size="sm"
            className="pointer-events-auto rounded-full shadow-sm"
            onClick={follow.jump}
          >
            <ArrowDownIcon aria-hidden="true" data-icon="inline-start" />
            Jump to latest
          </Button>
        </div>
      ) : null}

      {run ? (
        <RunQuestionsSheet
          runId={runId}
          workspaceId={run.workspace_id}
          open={ask}
          onOpenChange={(next) =>
            update(next ? { ask: "1" } : { ask: null, path: null, lines: null })
          }
          anchor={anchor}
          initialText={anchor ? anchorQuestion(selected?.step.id ?? null, anchor) : ""}
          baseUrl={baseUrl}
        />
      ) : null}
    </section>
  );
}

/** What every agent of `run` was told about it (the Input tab's "Run context"). */
/** Where a run's share-edited history is: its stored workflow's History sheet, else its
 * template's card (14.3). */
function editHistoryHref(run: RunDetail | null | undefined): string | null {
  if (!run) return null;
  if (run.workflow.version != null) {
    return `/workflows/${encodeURIComponent(run.workflow.id)}?history=1`;
  }
  return run.template_id ? `/templates#template-${encodeURIComponent(run.template_id)}` : null;
}

function runContext(run: RunDetail | null | undefined): RunContextView | null {
  if (!run) return null;
  return {
    repoUrl: run.repo?.url ?? null,
    // A spec file run's input is only the file's name; its agents are told the file instead.
    request: run.input.trim() && !run.spec_file ? run.input : null,
    issue: run.jira_brief ?? null,
    review: run.pr_review_brief ?? null,
    spec: run.spec_file ?? null,
    rules: run.rule_files ?? null,
    templateParameters: run.template_parameters ?? null,
  };
}

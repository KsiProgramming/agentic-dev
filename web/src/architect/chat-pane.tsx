"use client";

import {
  CircleAlertIcon,
  LoaderCircleIcon,
  MessageSquarePlusIcon,
  SendIcon,
  SparklesIcon,
  SquareIcon,
} from "lucide-react";
import Link from "next/link";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { useGithubUser } from "@/api/queries";
import { ApiError } from "@/api/errors";
import { Duration, Money } from "@/components/display";
import { EstimateDelta } from "./estimate";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import { AgentMessage } from "@/runs/console/agent-message";
import { ProviderChoice, copilotOptions, type RunProvider } from "@/runs/new-run/provider-choice";
import { useReadiness } from "@/runs/new-run/readiness";
import { RepoCombobox } from "@/runs/new-run/repo-combobox";
import { useDefaultProvider } from "@/runs/new-run/use-default-provider";
import type { Edit } from "@/workflows/edits";
import type { GraphOp } from "@/workflows/ops";

import { isLive, useDraftEvents, type Draft } from "./api";
import {
  alsoAdds,
  applySelection,
  decisionOf,
  groupChanges,
  opsOf,
  refusalText,
  withDependencies,
  withoutDependents,
  type Change,
} from "./changes";
import { toolLabel } from "./draft-activity";
import { badgeOfDraft, outcomeText } from "./status";
import {
  decisionText,
  hasLiveTurn,
  useAsk,
  useDecide,
  useStopTurn,
  useThread,
  useThreads,
  type AskTarget,
  type ThreadMode,
  type GraphOpJson,
} from "./thread";

/** The longest message the API takes (`MAX_MESSAGE_CHARS`). */
export const MAX_MESSAGE_CHARS = 4000;

const REPO = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

/** What the pane asks the canvas to draw: the current spec with these ops applied, marked as a
 * diff, and locked until the proposal is decided. */
export interface ProposalPreview {
  turnId: string;
  ops: GraphOp[];
}

/** The line a running turn shows: what it did last, from its events. */
const TOOL_LINES: Record<string, string> = {
  get_repo_profile: "Reading the repo profile…",
  list_primitives: "Reading the catalog of steps…",
  list_custom_nodes: "Looking at the workspace's composites…",
  propose_ops: "Checking a proposal…",
};

export function activityLine(events: { type: string; payload: Record<string, unknown> }[]): string {
  for (const event of [...events].reverse()) {
    if (event.type === "tool_call") {
      const name = toolLabel(String(event.payload.name ?? "")).replace("architect.", "");
      return TOOL_LINES[name] ?? `Calling ${name}…`;
    }
    if (event.type === "tool_result") return "Reading what the tool answered…";
  }
  return "Thinking…";
}

/** The first line of a message, cut for an edit's label. */
function firstLine(text: string, max = 60): string {
  const line = text.trim().split("\n")[0] ?? "";
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

const REFUSALS: Record<string, string> = {
  turn_in_progress: "The Architect is still working on the last message.",
  message_empty: "Write what you want the Architect to do or explain.",
  message_too_long: `Keep the message to ${MAX_MESSAGE_CHARS} characters.`,
};

/**
 * The Architect's chat for one workflow (9.5), docked to the builder canvas: the conversation as a
 * list of turns, each proposal as a list of changes to tick, and a composer. It tells the canvas
 * what to preview (`onPreview`) and hands it the edit to keep when a person accepts (`onAccept`);
 * the canvas stays the one place a workflow changes. Everything the Architect or a person wrote is
 * shown as text or sanitised Markdown.
 */
export function ArchitectChat({
  workspaceId,
  workflowId,
  baseVersion,
  pendingOps,
  spec,
  active,
  readOnly,
  onPreview,
  onAccept,
  onHighlight,
  initialMode = "assisted",
  initialMessage,
  initialRepo,
  baseUrl,
}: {
  workspaceId: string;
  workflowId: string;
  /** What a new conversation starts as (9.7): `manual` when the person chose to build it
   * themselves. */
  initialMode?: ThreadMode;
  /** Text to open the composer with, not sent (what "Build it yourself" carries over). */
  initialMessage?: string;
  initialRepo?: string;
  /** The stored version the canvas shows. */
  baseVersion: number;
  /** The canvas's unsaved edits, as ops on that version. */
  pendingOps: GraphOp[];
  /** The canvas as it stands (unsaved edits applied): what a proposal must apply to. */
  spec: unknown;
  /** Whether the Architect tab is the one shown; the preview is drawn only then. */
  active: boolean;
  /** An older version is on the canvas: nothing to ask about. */
  readOnly: boolean;
  onPreview: (preview: ProposalPreview | null) => void;
  /** Keeps the edit on the canvas; false when the canvas refused it. */
  onAccept: (edit: Edit) => boolean;
  onHighlight?: (nodeId: string | null) => void;
  baseUrl?: string;
}) {
  const threads = useThreads(workspaceId, workflowId, baseUrl);
  const [picked, setPicked] = useState<string | null>(null);
  const [fresh, setFresh] = useState(false);
  const threadId = fresh ? picked : (picked ?? threads.data?.[0]?.id ?? null);
  const thread = useThread(workspaceId, threadId, baseUrl);
  const turns = useMemo(() => thread.data?.turns ?? [], [thread.data]);
  const live = hasLiveTurn(thread.data);
  const lastId = turns.at(-1)?.id ?? null;

  // The turn whose decision was just made: its proposal is not offered again while the thread is
  // read back, or the accepted ops would be checked against a canvas that already holds them.
  const [settled, setSettled] = useState<string | null>(null);

  // The proposal a person can still act on: the last turn with ops and no decision.
  const manual = thread.data?.mode === "manual";
  const proposal = useMemo(() => {
    // A Suggest only thread never proposes: its turns have no ops, and none is ever offered.
    if (manual) return null;
    for (let i = turns.length - 1; i >= 0; i--) {
      const turn = turns[i];
      if (turn.kind === "message" && turn.ops.length > 0 && turn.decision === null) {
        const open = turn.status === "valid" || turn.status === "invalid";
        return open && turn.id !== settled ? turn : null;
      }
      if (turn.ops.length > 0) return null;
    }
    return null;
  }, [turns, settled, manual]);

  const changes = useMemo(
    () => (proposal ? groupChanges(proposal.ops as unknown as GraphOp[], undefined) : []),
    [proposal],
  );
  // Every change is ticked until the person unticks one.
  const [ticks, setTicks] = useState<{ turn: string; selected: Set<string> } | null>(null);
  const selected = useMemo(
    () =>
      ticks && proposal && ticks.turn === proposal.id
        ? ticks.selected
        : new Set(changes.map((c) => c.id)),
    [ticks, proposal, changes],
  );
  const proposalOps = useMemo(
    () => (proposal ? (proposal.ops as unknown as GraphOp[]) : []),
    [proposal],
  );
  const chosen = useMemo(
    () => opsOf(selected, changes, proposalOps),
    [selected, changes, proposalOps],
  );
  const whole = useMemo(() => applySelection(spec, proposalOps), [spec, proposalOps]);
  const result = useMemo(() => applySelection(spec, chosen), [spec, chosen]);
  const valid = proposal?.status === "valid";
  const stale = valid && !whole.ok;
  const previewable = valid && !stale && result.ok;

  useEffect(() => {
    onPreview(active && proposal && previewable ? { turnId: proposal.id, ops: chosen } : null);
  }, [active, proposal, previewable, chosen, onPreview]);
  useEffect(() => () => onPreview(null), [onPreview]);

  // The thread opens on its latest turn: that is where the proposal and its buttons are.
  const end = useRef<HTMLDivElement>(null);
  const lastStatus = turns.at(-1)?.status;
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [turns.length, lastStatus, threadId]);

  const ask = useAsk(workspaceId, workflowId, baseUrl);
  const decide = useDecide(workspaceId, baseUrl);
  const [sendError, setSendError] = useState<string | null>(null);

  function tick(change: Change, on: boolean) {
    if (!proposal) return;
    setTicks({
      turn: proposal.id,
      selected: on
        ? withDependencies(new Set([...selected, change.id]), changes)
        : withoutDependents(selected, changes, change.id),
    });
  }

  function settle(turn: Draft, picks: ReadonlySet<string>, accept: boolean) {
    if (accept) {
      const ops = opsOf(picks, changes, proposalOps);
      const ok = onAccept({
        label: `Architect: ${firstLine(turn.goal)}`,
        ops,
        architectTurn: turn.id,
      });
      if (!ok) return;
    }
    setSettled(turn.id);
    decide.mutate({ turn, decision: decisionOf(picks, changes) });
  }

  async function send(message: string, target: AskTarget): Promise<boolean> {
    setSendError(null);
    try {
      const turn = await ask.mutateAsync({
        message,
        base: { baseVersion, pendingOps: pendingOps as unknown as GraphOpJson[] },
        target,
      });
      setPicked(turn.thread_id);
      setFresh(false);
      return true;
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null;
      setSendError((code && REFUSALS[code]) || (err instanceof Error ? err.message : String(err)));
      return false;
    }
  }

  if (threads.isPending) return <LoadingState label="Loading the conversation…" className="p-4" />;
  if (threads.isError) {
    return <ErrorState message={threads.error.message} onRetry={() => void threads.refetch()} />;
  }
  if (threadId !== null && thread.isPending) {
    return <LoadingState label="Loading the conversation…" className="p-4" />;
  }
  if (threadId !== null && thread.isError) {
    return <ErrorState message={thread.error.message} onRetry={() => void thread.refetch()} />;
  }

  const hasThread = threadId !== null && thread.data !== null && thread.data !== undefined;
  return (
    <div data-testid="architect-chat" className="flex min-h-0 flex-1 flex-col">
      {hasThread ? (
        <div className="flex items-center justify-between gap-2 border-b px-4 py-2">
          <span className="min-w-0 truncate text-caption text-muted-foreground">
            <span data-testid="thread-mode">{manual ? "Suggest only" : "Propose changes"}</span> ·{" "}
            {turns.length} {turns.length === 1 ? "turn" : "turns"} ·{" "}
            <span className="font-mono">{thread.data?.repo}</span>
          </span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={live}
            onClick={() => {
              setFresh(true);
              setPicked(null);
              setSendError(null);
            }}
          >
            <MessageSquarePlusIcon aria-hidden="true" data-icon="inline-start" />
            New conversation
          </Button>
        </div>
      ) : null}
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-4">
        {hasThread ? (
          turns.map((turn) => (
            <TurnItem
              key={turn.id}
              turn={turn}
              workspaceId={workspaceId}
              baseUrl={baseUrl}
              proposal={
                proposal?.id === turn.id
                  ? {
                      changes,
                      selected,
                      stale,
                      refusal: !result.ok && !stale ? refusalText(result.error) : null,
                      pending: decide.isPending,
                      onTick: tick,
                      onAcceptAll: () => settle(turn, new Set(changes.map((c) => c.id)), true),
                      onAcceptSelected: () => settle(turn, selected, true),
                      onReject: () => settle(turn, new Set(), false),
                      onHighlight,
                    }
                  : null
              }
            />
          ))
        ) : (
          <EmptyState
            icon={SparklesIcon}
            message="Ask the Architect to change this workflow or explain it."
            description="It reads this workflow as it is now, unsaved edits included. Nothing changes until you accept."
          />
        )}
        {decide.isError ? (
          <Alert variant="destructive">
            <AlertDescription>{decide.error.message}</AlertDescription>
          </Alert>
        ) : null}
        <div ref={end} aria-hidden="true" />
      </div>
      {readOnly ? (
        <p className="border-t px-4 py-3 text-meta text-foreground-secondary">
          This is an older version. Open the latest to talk to the Architect.
        </p>
      ) : (
        <Composer
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          key={`${initialMode}|${initialMessage ?? ""}|${initialRepo ?? ""}`}
          newThread={!hasThread}
          initialMode={initialMode}
          initialMessage={initialMessage}
          initialRepo={initialRepo}
          live={live}
          sending={ask.isPending}
          error={sendError}
          onSend={(message, repo) =>
            send(
              message,
              hasThread && lastId
                ? { kind: "thread", lastTurnId: lastId }
                : { kind: "new", ...repo! },
            )
          }
        />
      )}
    </div>
  );
}

interface ProposalProps {
  changes: Change[];
  selected: ReadonlySet<string>;
  stale: boolean;
  refusal: string | null;
  pending: boolean;
  onTick: (change: Change, on: boolean) => void;
  onAcceptAll: () => void;
  onAcceptSelected: () => void;
  onReject: () => void;
  onHighlight?: (nodeId: string | null) => void;
}

function TurnItem({
  turn,
  proposal,
  workspaceId,
  baseUrl,
}: {
  turn: Draft;
  proposal: ProposalProps | null;
  workspaceId: string;
  baseUrl?: string;
}) {
  const stop = useStopTurn(workspaceId, baseUrl);
  const badge = badgeOfDraft(turn);
  const running = isLive(turn.status);
  const outcome = turn.status === "failed" ? outcomeText(turn) : null;
  const usage = turn.usage;
  return (
    <article data-testid="architect-turn" data-turn={turn.id} className="flex flex-col gap-2">
      <div className="rounded-lg bg-surface-subtle px-3 py-2">
        <p className="text-caption font-medium text-muted-foreground">You</p>
        <p className="text-body break-words whitespace-pre-wrap">{turn.goal}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-meta text-foreground-secondary">
        <StatusBadge status={badge.status} label={badge.label} />
        {turn.active_ms !== null ? <Duration ms={turn.active_ms} /> : null}
        {!running && usage ? (
          <>
            {turn.rounds.length > 0 ? (
              <span>
                {turn.rounds.length} {turn.rounds.length === 1 ? "round" : "rounds"}
              </span>
            ) : null}
            <Money
              focusable={false}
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
          </>
        ) : null}
        {turn.kind === "message" ? (
          <Link
            href={`/workflows/drafts/${encodeURIComponent(turn.id)}`}
            className="ml-auto text-caption underline underline-offset-4"
          >
            Activity
          </Link>
        ) : null}
      </div>
      {running ? (
        <div className="flex items-center justify-between gap-2">
          <LiveLine workspaceId={workspaceId} turn={turn} baseUrl={baseUrl} />
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={stop.isPending}
            onClick={() => stop.mutate(turn)}
          >
            <SquareIcon aria-hidden="true" data-icon="inline-start" />
            Stop
          </Button>
        </div>
      ) : null}
      {outcome ? (
        <Alert variant="destructive">
          <AlertDescription>{outcome}</AlertDescription>
        </Alert>
      ) : null}
      {turn.final_text.trim() ? (
        <div className="rounded-lg border px-3 py-2">
          <AgentMessage text={turn.final_text} />
        </div>
      ) : null}
      {turn.kind === "goal" && turn.accepted_workflow_id ? (
        <p className="text-meta text-foreground-secondary">
          Accepted as version {turn.accepted_version}
        </p>
      ) : null}
      {turn.kind === "message" && turn.ops.length > 0 ? (
        <ProposalBlock turn={turn} proposal={proposal} />
      ) : null}
    </article>
  );
}

function LiveLine({
  workspaceId,
  turn,
  baseUrl,
}: {
  workspaceId: string;
  turn: Draft;
  baseUrl?: string;
}) {
  const events = useDraftEvents(workspaceId, turn.id, turn.status, baseUrl);
  const line =
    turn.status === "queued"
      ? "Waiting for a worker…"
      : activityLine((events.data ?? []) as { type: string; payload: Record<string, unknown> }[]);
  return (
    <p
      role="status"
      className="flex min-w-0 items-center gap-2 text-meta text-foreground-secondary"
    >
      <LoaderCircleIcon aria-hidden="true" className="size-4 shrink-0 motion-safe:animate-spin" />
      <span className="truncate">{line}</span>
    </p>
  );
}

function ProposalBlock({ turn, proposal }: { turn: Draft; proposal: ProposalProps | null }) {
  const all = useMemo(() => groupChanges(turn.ops as unknown as GraphOp[], undefined), [turn.ops]);
  const heading = useId();
  if (turn.decision) {
    return (
      <section
        aria-labelledby={heading}
        data-testid="proposal-block"
        className="rounded-lg border px-3 py-2"
      >
        <p id={heading} className="text-meta font-medium">
          {decisionText(turn.decision)}
        </p>
        <ChangeList
          changes={all}
          // Which were taken matters only when some were not: all or none says it already.
          marks={
            turn.decision.outcome === "partial"
              ? new Map(turn.decision.changes.map((c) => [c.id, c.accepted]))
              : undefined
          }
        />
      </section>
    );
  }
  const issues = turn.status === "invalid" ? turn.issues : [];
  const opError = turn.status === "invalid" ? turn.op_error : null;
  if (!proposal) {
    return (
      <section
        aria-labelledby={heading}
        data-testid="proposal-block"
        className="rounded-lg border px-3 py-2"
      >
        <p id={heading} className="text-meta font-medium">
          Not decided
        </p>
        <ChangeList changes={all} />
      </section>
    );
  }
  const { changes, selected, stale, refusal, pending } = proposal;
  const invalid = turn.status !== "valid";
  const count = changes.filter((c) => selected.has(c.id)).length;
  const reason = invalid
    ? "The proposal is not valid."
    : stale
      ? "The workflow changed since you asked; ask again."
      : refusal;
  const reasonId = `${heading}-reason`;
  return (
    <section
      aria-labelledby={heading}
      data-testid="proposal-block"
      className="flex flex-col gap-3 rounded-lg border px-3 py-3"
    >
      <p id={heading} className="text-meta font-medium">
        {invalid
          ? "Proposal that is not valid"
          : `The Architect proposes ${changes.length} ${changes.length === 1 ? "change" : "changes"}`}
      </p>
      {invalid || stale ? (
        <>
          <ChangeList changes={changes} />
          {issues.length > 0 ? (
            <ul className="flex flex-col gap-1 text-meta text-status-failed">
              {issues.map((issue, i) => (
                <li key={i} className="flex gap-1">
                  <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                  <span>
                    {String(issue.message ?? issue.code)}
                    {issue.node_id ? ` (${String(issue.node_id)})` : ""}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          {opError ? (
            <p className="flex gap-1 text-meta text-status-failed">
              <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
              <span>{String(opError.message ?? opError.code)}</span>
            </p>
          ) : null}
          <p role="status" id={reasonId} className="text-meta text-foreground-secondary">
            {reason}
          </p>
        </>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="Changes">
          {changes.map((change) => (
            <ChangeRow
              key={change.id}
              change={change}
              extra={alsoAdds(change, changes).filter((c) => !selected.has(c.id))}
              checked={selected.has(change.id)}
              disabled={pending}
              onTick={(on) => proposal.onTick(change, on)}
              onHighlight={proposal.onHighlight}
            />
          ))}
        </ul>
      )}
      {!invalid && !stale && turn.estimate ? (
        <EstimateDelta after={turn.estimate} before={turn.estimate_before} />
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        {invalid || stale ? null : (
          <>
            <Button type="button" size="sm" disabled={pending} onClick={proposal.onAcceptAll}>
              Accept all
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={pending || count === 0 || refusal !== null}
              aria-describedby={refusal ? reasonId : undefined}
              onClick={proposal.onAcceptSelected}
            >
              Accept selected ({count})
            </Button>
          </>
        )}
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={pending}
          onClick={proposal.onReject}
        >
          Reject
        </Button>
      </div>
      {!invalid && !stale && refusal ? (
        <p role="status" id={reasonId} className="text-meta text-status-failed">
          {refusal}
        </p>
      ) : null}
    </section>
  );
}

const KIND_LABEL: Record<Change["kind"], string> = {
  add: "Add",
  change: "Change",
  remove: "Remove",
  move: "Move",
  wrap: "Wrap in",
};

function ChangeList({ changes, marks }: { changes: Change[]; marks?: Map<string, boolean> }) {
  return (
    <ul className="flex flex-col gap-1" aria-label="Changes">
      {changes.map((change) => (
        <li key={change.id} className="flex flex-col text-meta">
          <span>
            {marks ? (marks.get(change.id) ? "Accepted · " : "Refused · ") : null}
            {KIND_LABEL[change.kind]} <span className="font-mono">{change.nodeId}</span>
          </span>
          {change.rationale ? (
            <span className="text-caption text-foreground-secondary">{change.rationale}</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function ChangeRow({
  change,
  extra,
  checked,
  disabled,
  onTick,
  onHighlight,
}: {
  change: Change;
  extra: Change[];
  checked: boolean;
  disabled: boolean;
  onTick: (on: boolean) => void;
  onHighlight?: (nodeId: string | null) => void;
}) {
  const id = useId();
  return (
    <li
      className="flex items-start gap-2"
      onMouseEnter={() => onHighlight?.(change.nodeId)}
      onMouseLeave={() => onHighlight?.(null)}
      onFocus={() => onHighlight?.(change.nodeId)}
      onBlur={() => onHighlight?.(null)}
    >
      <Checkbox
        id={id}
        checked={checked}
        disabled={disabled}
        aria-describedby={extra.length > 0 ? `${id}-also` : undefined}
        onCheckedChange={(value) => onTick(value === true)}
        className="mt-0.5"
      />
      <div className="flex min-w-0 flex-col">
        <label htmlFor={id} className="text-meta">
          {KIND_LABEL[change.kind]} <span className="font-mono">{change.nodeId}</span>
        </label>
        {change.rationale ? (
          <span className="text-caption text-foreground-secondary">{change.rationale}</span>
        ) : null}
        {extra.length > 0 ? (
          <span id={`${id}-also`} className="text-caption text-foreground-secondary">
            Also adds <span className="font-mono">{extra.map((c) => c.nodeId).join(", ")}</span>
          </span>
        ) : null}
      </div>
    </li>
  );
}

function Composer({
  workspaceId,
  baseUrl,
  newThread,
  initialMode,
  initialMessage,
  initialRepo,
  live,
  sending,
  error,
  onSend,
}: {
  workspaceId: string;
  baseUrl?: string;
  /** The first message of a conversation: it also asks for the repo, the provider and whether
   * the Architect proposes changes or only suggests (9.7). */
  newThread: boolean;
  initialMode: ThreadMode;
  initialMessage?: string;
  initialRepo?: string;
  live: boolean;
  sending: boolean;
  error: string | null;
  onSend: (
    message: string,
    repo?: {
      repo: string;
      mode: ThreadMode;
      provider: RunProvider;
      copilotConnectionId?: string;
    },
  ) => Promise<boolean>;
}) {
  const ids = { message: useId(), repo: useId(), mode: useId() };
  const [message, setMessage] = useState(initialMessage ?? "");
  const [repo, setRepo] = useState(initialRepo ?? "");
  const [mode, setMode] = useState<ThreadMode>(initialMode);
  const [problem, setProblem] = useState<string | null>(null);
  const readiness = useReadiness({ workspaceId, baseUrl });
  const githubUser = useGithubUser({ workspaceId, baseUrl });
  const defaultProvider = useDefaultProvider({ workspaceId, baseUrl });
  const [pick, setPick] = useState<{ provider: RunProvider; connectionId: string } | null>(null);
  const accounts = copilotOptions(githubUser.data, githubUser.isError).usable;
  const provider: RunProvider =
    pick?.provider ??
    (defaultProvider.provider === "copilot" && accounts[0] ? "copilot" : "claude");
  const connectionId = pick?.connectionId ?? accounts[0]?.id ?? "";
  const repos = readiness.repos;
  const selectedRepo = repos.find((r) => r.full_name === repo);
  const text = message.trim();
  const busy = live || sending;

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (busy) return;
    if (!text) {
      setProblem("Write what you want the Architect to do or explain.");
      return;
    }
    if (text.length > MAX_MESSAGE_CHARS) {
      setProblem(`The message is ${text.length} characters; at most ${MAX_MESSAGE_CHARS}.`);
      return;
    }
    if (newThread && !REPO.test(repo.trim())) {
      setProblem("Pick a repository, as owner/name.");
      return;
    }
    setProblem(null);
    const sent = await onSend(
      text,
      newThread
        ? {
            repo: repo.trim(),
            mode,
            provider,
            copilotConnectionId: provider === "copilot" ? connectionId || undefined : undefined,
          }
        : undefined,
    );
    if (sent) setMessage("");
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  }

  return (
    <form
      onSubmit={(e) => void submit(e)}
      noValidate
      className="flex flex-col gap-3 border-t px-4 py-3"
    >
      {newThread ? (
        <>
          <Field>
            <FieldLabel id={ids.mode}>New conversation</FieldLabel>
            <Tabs value={mode} onValueChange={(next) => setMode(next as ThreadMode)}>
              <TabsList variant="segmented" aria-labelledby={ids.mode} className="w-full">
                <TabsTrigger value="assisted" disabled={busy} aria-controls={undefined}>
                  Propose changes
                </TabsTrigger>
                <TabsTrigger value="manual" disabled={busy} aria-controls={undefined}>
                  Suggest only
                </TabsTrigger>
              </TabsList>
            </Tabs>
            <FieldDescription id={`${ids.mode}-help`}>
              {mode === "manual"
                ? "The Architect checks the workflow and answers in text. It never proposes changes."
                : "The Architect can propose changes you accept on the canvas."}
            </FieldDescription>
          </Field>
          <Field>
            <FieldLabel htmlFor={ids.repo}>Repository</FieldLabel>
            {repos.length > 0 ? (
              <RepoCombobox
                id={ids.repo}
                repos={repos}
                value={selectedRepo?.html_url ?? ""}
                onChange={(url) => setRepo(repos.find((r) => r.html_url === url)?.full_name ?? "")}
                manageUrl={readiness.manageUrl}
                invalid={false}
                describedBy={`${ids.repo}-help`}
                disabled={busy}
              />
            ) : (
              <Input
                id={ids.repo}
                value={repo}
                autoComplete="off"
                spellCheck={false}
                className="font-mono"
                placeholder="owner/name"
                disabled={busy}
                aria-describedby={`${ids.repo}-help`}
                onChange={(e) => setRepo(e.target.value)}
              />
            )}
            <FieldDescription id={`${ids.repo}-help`}>
              The Architect reads its profile to design for its real stack.
            </FieldDescription>
          </Field>
          <ProviderChoice
            provider={provider}
            connectionId={connectionId}
            onChange={(next, id) => setPick({ provider: next, connectionId: id })}
            accounts={githubUser.data}
            failed={githubUser.isError}
            disabled={busy}
          />
        </>
      ) : null}
      <Field data-invalid={problem || error ? true : undefined}>
        <FieldLabel htmlFor={ids.message} className="sr-only">
          Message to the Architect
        </FieldLabel>
        <Textarea
          id={ids.message}
          rows={2}
          value={message}
          disabled={busy}
          placeholder={
            live
              ? "The Architect is working. Wait, or stop it."
              : newThread && mode === "manual"
                ? "What would you change?"
                : "Add a performance reviewer before the PR"
          }
          aria-invalid={problem || error ? true : undefined}
          aria-describedby={`${ids.message}-help`}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <FieldDescription
          id={`${ids.message}-help`}
          className={cn((problem || error) && "text-status-failed")}
        >
          {problem ?? error ?? (
            <>
              Enter sends, Shift+Enter adds a line.{" "}
              <span className="tabular-nums">
                {text.length} / {MAX_MESSAGE_CHARS}
              </span>
            </>
          )}
        </FieldDescription>
      </Field>
      <div className="flex justify-end">
        <Button type="submit" size="sm" disabled={busy}>
          {sending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : (
            <SendIcon aria-hidden="true" data-icon="inline-start" />
          )}
          {sending ? "Sending…" : "Send"}
        </Button>
      </div>
    </form>
  );
}

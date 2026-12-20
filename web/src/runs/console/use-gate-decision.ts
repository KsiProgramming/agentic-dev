"use client";

import { useMemo, useState } from "react";
import { toast } from "sonner";

import { createApiClient } from "@/api/client";
import { ApiError, failure } from "@/api/errors";

import {
  groupChanges,
  withDependencies,
  withoutDependents,
  type Change,
} from "@/architect/changes";

import type { PendingAdaptation } from "../adaptation";
import type { GateSelection, PendingGate } from "../gates";
import { optionalWrites } from "../plans";
import type { Review, ReviewComment } from "../review";
import { useGateEdits, type GateEdits } from "./use-gate-edits";
import { useGateShortcuts } from "./use-gate-shortcuts";

export type Decision = "approve" | "reject" | "changes";

/** One comment of a request for changes (7.8): on `item`, a thing the gate showed. */
export interface ChangeComment {
  item: string;
  text: string;
}

/** The items chosen at a selection gate (6.7): the preselected ones until the approver changes
 * them. `keys` keeps the gate's item order. */
export interface GateChoice {
  select: GateSelection;
  chosen: ReadonlySet<string>;
  /** The chosen keys, in the gate's item order: what the approval sends. */
  keys: string[];
  count: number;
  /** Why the approval cannot be sent yet (fewer than `select.min` chosen), else null. */
  blocked: string | null;
  toggle: (key: string, on: boolean) => void;
  all: () => void;
  clear: () => void;
}

function useGateChoice(select: GateSelection | null): GateChoice | null {
  const [chosen, setChosen] = useState<ReadonlySet<string>>(
    () => new Set(select?.preselected ?? []),
  );
  if (!select) return null;
  const keys = select.keys.filter((k) => chosen.has(k));
  const short = select.min - keys.length;
  return {
    select,
    chosen,
    keys,
    count: keys.length,
    blocked:
      short > 0 ? `Select at least ${select.min} ${select.min === 1 ? "item" : "items"}.` : null,
    toggle: (key, on) =>
      setChosen((previous) => {
        const next = new Set(previous);
        if (on) next.add(key);
        else next.delete(key);
        return next;
      }),
    all: () => setChosen(new Set(select.keys)),
    clear: () => setChosen(new Set()),
  };
}

/** The changes of the Architect's proposal at a checkpoint the approver takes (9.8): all of them
 * until they untick some. Ticking a change ticks what it needs; unticking one unticks what needs
 * it. */
export interface AdaptationChoice {
  adaptation: PendingAdaptation;
  changes: Change[];
  selected: ReadonlySet<string>;
  count: number;
  /** The indices of the proposal's ops to take, in order; null when all of them are taken. */
  opIndexes: number[] | null;
  blocked: string | null;
  toggle: (change: Change, on: boolean) => void;
  all: () => void;
}

function useAdaptationChoice(adaptation: PendingAdaptation | null): AdaptationChoice | null {
  const changes = useMemo(() => (adaptation ? groupChanges(adaptation.ops) : []), [adaptation]);
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    () => new Set(changes.map((c) => c.id)),
  );
  if (!adaptation) return null;
  const everything = changes.every((c) => selected.has(c.id));
  const indexes = changes
    .filter((c) => selected.has(c.id))
    .flatMap((c) => c.opIndexes)
    .sort((a, b) => a - b);
  return {
    adaptation,
    changes,
    selected,
    count: changes.filter((c) => selected.has(c.id)).length,
    opIndexes: everything ? null : indexes,
    blocked: selected.size === 0 ? "Choose at least one change, or reject the proposal." : null,
    toggle: (change, on) =>
      setSelected((previous) =>
        on
          ? withDependencies(new Set([...previous, change.id]), changes)
          : withoutDependents(previous, changes, change.id),
      ),
    all: () => setSelected(new Set(changes.map((c) => c.id))),
  };
}

/** What the approver chose for a review comment (13.12). */
export type Mark = "send" | "dismiss" | "leave";

/** The marks a gate opens with: blocking comments are "send" while a round is left, comments
 * dismissed in an earlier pass are "dismiss", all others "leave". */
export function initialMarks(review: Review | null): Record<string, Mark> {
  const marks: Record<string, Mark> = {};
  for (const c of review?.comments ?? []) {
    marks[c.fingerprint] = review?.dismissedBefore.includes(c.fingerprint)
      ? "dismiss"
      : c.blocking && (review?.roundsLeft ?? 0) > 0
        ? "send"
        : "leave";
  }
  return marks;
}

/** What the API says when it refuses the dismissals or send-back of a decision (13.6, 13.12),
 * for people. */
const DISMISSAL_REFUSED: Record<string, string> = {
  dismiss_not_allowed: "Comments cannot be dismissed on this decision.",
  send_back_not_allowed: "Findings cannot be sent back on this gate. Reload the review.",
  unknown_send_back:
    "A comment you sent back is not on this gate. Reload the review and mark it again.",
  duplicate_send_back: "A comment was sent back twice. Reload the review and mark it again.",
  send_back_and_dismiss:
    "A comment was both sent back and dismissed. Reload the review and mark it again.",
  unknown_dismissal:
    "A comment you dismissed is not on this gate. Reload the review and dismiss again.",
  duplicate_dismissal: "A comment was dismissed twice. Reload the review and dismiss again.",
};

/** The comment the approver chose to look at: its file (the writer's node and the path) and
 * line, which the diff opens at. */
export interface ReviewFocus {
  nodeId: string;
  path: string;
  line: number | null;
  /** Bumped by each choice, so choosing the same comment again scrolls to it again. */
  nonce: number;
}

export interface GateDecision {
  runId: string;
  baseUrl: string | undefined;
  gate: PendingGate;
  edits: GateEdits;
  /** A selection gate's chosen items (6.7); null for a gate that does not select. */
  choice: GateChoice | null;
  /** The proposal's changes taken (9.8); null for a gate that is not a proposal. */
  adaptationChoice: AdaptationChoice | null;
  /** The optional writes the approver ticked (14.5, the run record), by write id: none until
   * ticked. Approve sends them as `approve_writes`. */
  writes: ReadonlySet<string>;
  setWrite: (id: string, on: boolean) => void;
  /** What the approver chose for each review comment (13.12), by fingerprint. */
  marks: Readonly<Record<string, Mark>>;
  setMark: (fingerprint: string, mark: Mark) => void;
  /** The comments marked "dismiss"; an approval or a send-back carries them. */
  dismissed: ReadonlySet<string>;
  /** The comments marked "send back", in the review's order. */
  sendBack: string[];
  /** The comment chosen in the review's list; the review sheet opens at its file and line. */
  focus: ReviewFocus | null;
  /** Opens the review sheet at the comment's file and line. */
  openAt: (comment: ReviewComment) => void;
  /** The decision being sent. */
  pending: Decision | null;
  /** The decision the API accepted. */
  sent: Decision | null;
  /** Sending, or sent: the gate takes no other decision. */
  busy: boolean;
  /** Why the last decision was not accepted. */
  error: string | null;
  /** The review (sheet) is open. */
  details: boolean;
  setDetails: (open: boolean) => void;
  /** The Reject dialog is open. */
  rejecting: boolean;
  setRejecting: (open: boolean) => void;
  /** The Request changes dialog is open (7.8). */
  requesting: boolean;
  setRequesting: (open: boolean) => void;
  /** `findings` sends the comments marked "send back" as a request for changes (13.12). */
  decide: (
    decision: Decision,
    comment?: string,
    comments?: ChangeComment[],
    findings?: boolean,
  ) => Promise<void>;
}

/**
 * A decision at the gate `runId` waits at, as the approval dock and the Inbox both make it: the
 * approver's edits to its files, a selection gate's chosen items, Approve (with the edits or the
 * selection) and Reject (with a comment), a toast once the API took it, and `A` / `R` while
 * `shortcuts` is on. On a selection gate `A` opens the review, so nothing is approved without
 * its list being seen. Key the caller by the gate, so a new gate starts with no edits.
 */
export function useGateDecision({
  runId,
  gate,
  baseUrl,
  shortcuts,
  onDecided,
}: {
  runId: string;
  gate: PendingGate;
  baseUrl?: string;
  shortcuts: boolean;
  onDecided?: (decision: Decision) => void;
}): GateDecision {
  const [pending, setPending] = useState<Decision | null>(null);
  const [sent, setSent] = useState<Decision | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const busy = pending !== null || sent !== null;
  const [marks, setMarks] = useState<Record<string, Mark>>(() => initialMarks(gate.review));
  const [focus, setFocus] = useState<ReviewFocus | null>(null);
  const [writes, setWrites] = useState<ReadonlySet<string>>(() => new Set());
  const edits = useGateEdits(gate.changes);
  const choice = useGateChoice(gate.select);
  const adaptationChoice = useAdaptationChoice(gate.adaptation);

  const ordered = (gate.review?.comments ?? []).map((c) => c.fingerprint);
  const dismissed: ReadonlySet<string> = new Set(ordered.filter((f) => marks[f] === "dismiss"));
  const sendBack = ordered.filter((f) => marks[f] === "send");

  function setWrite(id: string, on: boolean) {
    setWrites((previous) => {
      const next = new Set(previous);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  function setMark(fingerprint: string, mark: Mark) {
    setMarks((previous) => ({ ...previous, [fingerprint]: mark }));
  }

  function openAt(comment: ReviewComment) {
    if (!comment.nodeId) return;
    setFocus((previous) => ({
      nodeId: comment.nodeId ?? "",
      path: comment.path,
      line: comment.line,
      nonce: (previous?.nonce ?? 0) + 1,
    }));
    setDetails(true);
  }

  async function decide(
    decision: Decision,
    comment?: string,
    comments?: ChangeComment[],
    findings = false,
  ) {
    if (busy) return;
    if (decision === "approve" && (choice?.blocked ?? adaptationChoice?.blocked)) {
      setError(choice?.blocked ?? adaptationChoice?.blocked ?? null);
      return;
    }
    // The dismissals go in the review's own order, whatever order they were chosen in. An
    // approval and a send-back carry them; a person's own comments alone do not.
    const dismissals =
      decision === "approve" || (decision === "changes" && findings)
        ? ordered.filter((fingerprint) => dismissed.has(fingerprint))
        : [];
    // Only the optional writes the approver ticked go; none are implied by approving.
    const approved = optionalWrites(gate.plans).filter((id) => writes.has(id));
    setPending(decision);
    setError(null);
    try {
      const {
        data,
        error: body,
        response,
      } = await createApiClient(baseUrl).POST("/runs/{run_id}/approvals", {
        params: { path: { run_id: runId } },
        body: {
          node_id: gate.nodeId,
          decision,
          ...(comment ? { comment } : {}),
          ...(decision === "changes" && comments ? { comments } : {}),
          ...(decision === "changes" && findings ? { send_back: sendBack } : {}),
          ...(decision === "approve" && edits.count > 0
            ? {
                edits: edits.edits.map((e) => ({
                  node_id: e.nodeId,
                  path: e.path,
                  content: e.content,
                })),
              }
            : {}),
          ...(decision === "approve" && choice ? { selection: choice.keys } : {}),
          ...(decision === "approve" && adaptationChoice?.opIndexes
            ? { adaptation: { ops: adaptationChoice.opIndexes } }
            : {}),
          ...(decision === "approve" && approved.length > 0 ? { approve_writes: approved } : {}),
          ...(dismissals.length > 0 ? { dismissed: dismissals } : {}),
        },
      });
      if (!data) throw new ApiError(response.status, body, "The decision was not accepted");
      setSent(decision);
      setRejecting(false);
      setRequesting(false);
      setDetails(false);
      // The gate goes away once the run moves on; the toast keeps the outcome visible.
      const done = gate.breaker
        ? decision === "approve"
          ? "Resumed"
          : "Cancelled"
        : gate.adaptation
          ? decision === "approve"
            ? "Accepted"
            : "Rejected"
          : decision === "approve"
            ? "Approved"
            : decision === "changes"
              ? findings
                ? "Sent back"
                : "Changes requested"
              : gate.onReject === "end"
                ? "Ended"
                : "Rejected";
      toast.success(`${done}: ${gate.title}`);
      onDecided?.(decision);
    } catch (err) {
      const refused =
        err instanceof ApiError && err.status === 422
          ? (DISMISSAL_REFUSED[err.code ?? ""] ??
            (err.code === "adaptation_decision_invalid"
              ? "These changes do not apply together to the run. Choose others, or reject."
              : undefined))
          : err instanceof ApiError && err.status === 409 && /no round left/.test(err.message)
            ? "No round is left to send findings back. Reload the review."
            : null;
      setError(refused ?? failure(err));
    } finally {
      setPending(null);
    }
  }

  useGateShortcuts({
    enabled: shortcuts && !busy,
    onApprove: () => (choice ? setDetails(true) : void decide("approve")),
    onReject: () => setRejecting(true),
  });

  return {
    runId,
    baseUrl,
    gate,
    edits,
    choice,
    adaptationChoice,
    writes,
    setWrite,
    marks,
    setMark,
    dismissed,
    sendBack,
    focus,
    openAt,
    pending,
    sent,
    busy,
    error,
    details,
    setDetails,
    rejecting,
    setRejecting,
    requesting,
    setRequesting,
    decide,
  };
}

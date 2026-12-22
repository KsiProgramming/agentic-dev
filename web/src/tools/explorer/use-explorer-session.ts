"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, failure } from "@/api/errors";

import {
  closeSession,
  openSession,
  sessionUrl,
  type ExchangeFrame,
  type ExplorerSessionInfo,
  type NotificationFrame,
  type SessionRef,
} from "./api";

/** The lists a server can say have changed. */
export type ListName = "tools" | "resources" | "prompts";

const CHANGED: Record<string, ListName> = {
  "notifications/tools/list_changed": "tools",
  "notifications/resources/list_changed": "resources",
  "notifications/prompts/list_changed": "prompts",
};

/** Why a session ended, in words. */
export const END_TEXT: Record<string, string> = {
  closed: "You disconnected.",
  idle: "It was idle too long.",
  expired: "It reached its time limit of 30 minutes.",
  secret_replaced: "The connection's secret was replaced.",
  connection_lost: "The connection to the server was lost.",
  shutdown: "The API was restarting.",
  lost: "The API no longer knows it.",
};

export type SessionState =
  | { phase: "connecting" }
  | { phase: "failed"; message: string }
  | { phase: "open"; info: ExplorerSessionInfo; ref: SessionRef }
  /** What was seen stays on screen; only asking the server again is over. */
  | { phase: "ended"; info: ExplorerSessionInfo; ref: SessionRef; reason: string };

export interface ExplorerSession {
  state: SessionState;
  /** Oldest first. */
  exchanges: ExchangeFrame[];
  notifications: NotificationFrame[];
  /** How many exchanges the API dropped: it keeps 200 or 4 MB. */
  dropped: number;
  /** Whether the server's notification stream is open; `null` until the API said. */
  stream: boolean | null;
  /** How many times each list was said to have changed. */
  changes: Record<ListName, number>;
  reconnect: () => void;
  disconnect: () => void;
  /** Note a failed request: `session_gone` ends the session here too. */
  failed: (error: unknown) => void;
}

interface Seen {
  exchanges: ExchangeFrame[];
  notifications: NotificationFrame[];
  dropped: number;
  stream: boolean | null;
  changes: Record<ListName, number>;
}

const NOTHING: Seen = {
  exchanges: [],
  notifications: [],
  dropped: 0,
  stream: null,
  changes: { tools: 0, resources: 0, prompts: 0 },
};

/** Puts `item` in `items` by its sequence number (a pending exchange is sent again once it is
 * answered), and lets go of what the API dropped. */
function upsert<T extends { seq: number }>(items: T[], item: T, dropped: number): T[] {
  const at = items.findIndex((i) => i.seq === item.seq);
  const next = at === -1 ? [...items, item] : items.map((i, n) => (n === at ? item : i));
  next.sort((a, b) => a.seq - b.seq);
  return next.filter((i) => i.seq > dropped);
}

/**
 * The page's session: connects when the page opens, follows the session's event stream and closes
 * it when the page is left. Reconnecting is always a click (requirements → Decisions).
 */
export function useExplorerSession(
  workspaceId: string,
  connectionId: string,
  baseUrl: string,
): ExplorerSession {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<SessionState>({ phase: "connecting" });
  const [seen, setSeen] = useState<Seen>(NOTHING);
  // The open session, so that leaving the page or disconnecting closes the right one.
  const current = useRef<{ ref: SessionRef; source: EventSource } | null>(null);

  const release = useCallback((tell: boolean) => {
    const open = current.current;
    if (!open) return;
    current.current = null;
    open.source.close();
    if (tell) closeSession(open.ref);
  }, []);

  const end = useCallback(
    (reason: string, tell = false) => {
      release(tell);
      setState((s) => (s.phase === "open" ? { ...s, phase: "ended", reason } : s));
    },
    [release],
  );

  useEffect(() => {
    let left = false;

    async function connect() {
      let info: ExplorerSessionInfo;
      try {
        info = await openSession(workspaceId, connectionId, baseUrl);
      } catch (err) {
        if (!left) setState({ phase: "failed", message: failure(err) });
        return;
      }
      const ref = { workspaceId, connectionId, sessionId: info.session_id, baseUrl };
      if (left) {
        closeSession(ref);
        return;
      }
      const source = new EventSource(sessionUrl(ref, "/events"));
      current.current = { ref, source };
      source.addEventListener("exchange", (message: MessageEvent<string>) => {
        const frame = JSON.parse(message.data) as ExchangeFrame;
        setSeen((s) => ({
          ...s,
          dropped: frame.dropped,
          exchanges: upsert(s.exchanges, frame, frame.dropped),
        }));
      });
      source.addEventListener("notification", (message: MessageEvent<string>) => {
        const frame = JSON.parse(message.data) as NotificationFrame;
        setSeen((s) => {
          const fresh = !s.notifications.some((n) => n.seq === frame.seq);
          const list = CHANGED[frame.method];
          return {
            ...s,
            dropped: frame.dropped,
            // A notification is one of the History's messages too.
            exchanges: upsert<ExchangeFrame>(s.exchanges, frame, frame.dropped),
            notifications: upsert(s.notifications, frame, frame.dropped),
            changes: fresh && list ? { ...s.changes, [list]: s.changes[list] + 1 } : s.changes,
          };
        });
      });
      source.addEventListener("stream", (message: MessageEvent<string>) => {
        const { open } = JSON.parse(message.data) as { open: boolean };
        setSeen((s) => ({ ...s, stream: open }));
      });
      source.addEventListener("closed", (message: MessageEvent<string>) => {
        const { reason } = JSON.parse(message.data) as { reason: string };
        end(reason);
      });
      // A dropped connection is retried by the browser; a refusal (the session is unknown) is not.
      source.onerror = () => {
        if (source.readyState === EventSource.CLOSED) end("lost");
      };
      setState({ phase: "open", info, ref });
    }

    void connect();
    const leave = () => release(true);
    window.addEventListener("pagehide", leave);
    return () => {
      left = true;
      window.removeEventListener("pagehide", leave);
      release(true);
    };
  }, [workspaceId, connectionId, baseUrl, attempt, end, release]);

  const reconnect = useCallback(() => {
    release(true);
    setState({ phase: "connecting" });
    setSeen(NOTHING);
    setAttempt((n) => n + 1);
  }, [release]);

  const disconnect = useCallback(() => end("closed", true), [end]);

  const failed = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.code === "session_gone") end("lost");
    },
    [end],
  );

  return { state, ...seen, reconnect, disconnect, failed };
}

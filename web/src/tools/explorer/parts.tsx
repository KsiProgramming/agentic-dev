"use client";

import { useQuery } from "@tanstack/react-query";
import { BanIcon, PlugZapIcon, RefreshCwIcon, RotateCwIcon, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { LG_UP, useMediaQuery } from "@/lib/use-media-query";
import { UntrustedMarkdown } from "@/components/markdown";
import { cn } from "@/lib/utils";

import type { SessionRef } from "./api";
import type { ExplorerSession, ListName } from "./use-explorer-session";

/** One of the server's lists, read when its tab is first opened. `stale`: the server said it
 * changed since; it is not reloaded until asked (tech-stack → MCP explorer). */
export function useList<T>(
  session: ExplorerSession,
  which: string,
  changed: ListName,
  load: (ref: SessionRef) => Promise<T[]>,
  enabled: boolean,
) {
  const open = session.state.phase === "open" ? session.state : null;
  const known = session.state.phase === "open" || session.state.phase === "ended";
  const sessionId = known ? (session.state as { ref: SessionRef }).ref.sessionId : "";
  const seenChanges = session.changes[changed];
  const query = useQuery({
    queryKey: ["explorer", sessionId, which],
    queryFn: async () => {
      try {
        return { items: await load(open!.ref), changes: seenChanges };
      } catch (err) {
        session.failed(err);
        throw err;
      }
    },
    enabled: enabled && open !== null,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  // Once the session is over there is nothing to ask: no Refresh, and Retry does nothing.
  return {
    ...query,
    refetch: () => (open ? query.refetch() : Promise.resolve(undefined)),
    stale: open !== null && query.data !== undefined && seenChanges > query.data.changes,
  };
}

/** A capability the server does not offer. */
export function NotOffered({ what }: { what: string }) {
  return (
    <EmptyState
      icon={BanIcon}
      message={`This server offers no ${what}.`}
      description="It did not list the capability when the session started."
    />
  );
}

/** What a tab says once there is no session to ask. */
export function Ended({ onReconnect }: { onReconnect: () => void }) {
  return (
    <EmptyState
      icon={PlugZapIcon}
      message="The session has ended."
      action={
        <Button type="button" onClick={onReconnect}>
          <RotateCwIcon aria-hidden="true" data-icon="inline-start" />
          Reconnect
        </Button>
      }
    />
  );
}

/** What `ListStates` needs of a list (one `useList`, or two shown as one). */
export interface Listed<T> {
  isError: boolean;
  error: Error | null;
  data?: { items: T[] };
  stale: boolean;
  isFetching: boolean;
  refetch: () => unknown;
}

/** A list's loading, error, empty and "the server says this changed" states around it. */
export function ListStates<T>({
  list,
  what,
  icon,
  children,
}: {
  list: Listed<T>;
  what: string;
  icon: LucideIcon;
  children: (items: T[]) => ReactNode;
}) {
  if (list.isError) {
    return <ErrorState message={list.error?.message} onRetry={() => void list.refetch()} />;
  }
  if (!list.data) return <LoadingState rows={4} label={`Loading the ${what}…`} />;
  return (
    <div className="flex flex-col gap-3">
      {list.stale ? (
        <Alert role="status">
          <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
            <span>The server says its {what} changed.</span>
            <Button
              type="button"
              variant="outline"
              disabled={list.isFetching}
              onClick={() => void list.refetch()}
            >
              <RefreshCwIcon aria-hidden="true" data-icon="inline-start" />
              Refresh
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {list.data.items.length === 0 ? (
        <EmptyState icon={icon} message={`The server lists no ${what}.`} />
      ) : (
        children(list.data.items)
      )}
    </div>
  );
}

/** A list on the left and what is chosen from it on the right (stacked below 1024 px). */
export function MasterDetail({
  list,
  detail,
  chosen,
}: {
  list: ReactNode;
  detail: ReactNode;
  /** What is chosen: below 1024 px the detail is scrolled into view when it changes. */
  chosen: string | number | null;
}) {
  const wide = useMediaQuery(LG_UP);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!wide && chosen !== null) ref.current?.scrollIntoView?.({ block: "nearest" });
  }, [chosen, wide]);
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
      <div className="min-w-0 overflow-hidden rounded-lg border bg-card lg:sticky lg:top-16">
        {list}
      </div>
      <div ref={ref} className="flex min-w-0 flex-col gap-4">
        {detail}
      </div>
    </div>
  );
}

/** The rows of a master list: real buttons, the chosen one marked. */
export function Rows({ children, label }: { children: ReactNode; label: string }) {
  return (
    <ul
      aria-label={label}
      className="max-h-96 divide-y divide-divider overflow-y-auto lg:max-h-[calc(100vh-8rem)]"
    >
      {children}
    </ul>
  );
}

export function Row({
  chosen,
  onChoose,
  children,
}: {
  chosen: boolean;
  onChoose: () => void;
  children: ReactNode;
}) {
  return (
    <li>
      <button
        type="button"
        aria-current={chosen ? "true" : undefined}
        onClick={onChoose}
        className={cn(
          "flex w-full min-w-0 flex-col gap-0.5 border-l-2 border-transparent px-3 py-2 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
          chosen && "border-primary bg-surface-subtle",
        )}
      >
        {children}
      </button>
    </li>
  );
}

/** A titled card: the header row on `surface-subtle`. */
export function Panel({
  title,
  actions,
  children,
}: {
  title: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    // Clipped, not hidden: a hidden overflow would stop a document's contents from sticking.
    <section className="min-w-0 overflow-clip rounded-lg border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-surface-subtle px-4 py-3">
        <h2 className="min-w-0 text-section font-semibold break-all">{title}</h2>
        {actions}
      </div>
      <div className="flex min-w-0 flex-col gap-4 p-4">{children}</div>
    </section>
  );
}

export function Label({ children }: { children: ReactNode }) {
  return <h3 className="text-caption font-medium text-muted-foreground">{children}</h3>;
}

/** Past this many characters a server's text is cut off until asked for whole. */
const LONG_TEXT = 5_000;

/** A box that grows with its text: it never scrolls on its own, and a very long one is cut with
 * "Show all". */
function Grows({
  length,
  className,
  children,
}: {
  length: number;
  className?: string;
  children: ReactNode;
}) {
  const id = useId();
  const [all, setAll] = useState(false);
  const cut = length > LONG_TEXT && !all;
  return (
    <div className="flex min-w-0 flex-col items-start gap-2">
      <div
        id={id}
        // A link or a fold reached by keyboard past the cut must be seen.
        onFocus={(event) => {
          const box = event.currentTarget;
          const below = event.target.getBoundingClientRect().bottom;
          if (cut && (box.scrollTop > 0 || below > box.getBoundingClientRect().bottom)) {
            box.scrollTop = 0;
            setAll(true);
          }
        }}
        className={cn(
          "w-full rounded-md border bg-surface-subtle p-3 text-meta text-foreground",
          cut && "max-h-128 overflow-hidden",
          className,
        )}
      >
        {children}
      </div>
      {length > LONG_TEXT ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-expanded={all}
          aria-controls={id}
          onClick={() => setAll(!all)}
        >
          {all ? "Show less" : "Show all"}
        </Button>
      ) : null}
    </div>
  );
}

/** Text from the server, shown as text. */
export function PlainText({ text, mono = false }: { text: string; mono?: boolean }) {
  return (
    <Grows length={text.length}>
      <pre className={cn("break-words whitespace-pre-wrap", mono ? "font-mono" : "font-sans")}>
        {text}
      </pre>
    </Grows>
  );
}

/** A server's Markdown in a box of its own (instructions, a prompt's message): nothing in it is
 * rendered as HTML, and a tag is shown as the text it is. */
export function MarkdownBox({ text }: { text: string }) {
  return (
    // As wide as its reading text, so the box is not mostly empty.
    <div className="max-w-3xl min-w-0">
      <Grows length={text.length}>
        <UntrustedMarkdown text={text} htmlAsText />
      </Grows>
    </div>
  );
}

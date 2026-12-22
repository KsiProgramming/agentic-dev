"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDownLeftIcon, ArrowUpRightIcon, HistoryIcon } from "lucide-react";
import { useState } from "react";

import { ApiError } from "@/api/errors";
import { Duration, RelativeTime } from "@/components/display";
import { JsonView } from "@/components/json-view";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { numberFormat } from "@/lib/locale";

import { getExchange, type ExchangeFrame, type SessionRef } from "./api";
import { Label, MasterDetail, Panel, Row, Rows } from "./parts";
import type { ExplorerSession } from "./use-explorer-session";

/** Where a message went: from the platform (`client`) or from the server. */
export function Direction({ from }: { from: "client" | "server" }) {
  const Icon = from === "client" ? ArrowUpRightIcon : ArrowDownLeftIcon;
  return (
    <span className="flex items-center gap-1 text-caption text-foreground-secondary">
      <Icon aria-hidden="true" className="size-3.5" />
      {from === "client" ? "Sent" : "From the server"}
    </span>
  );
}

function ExchangeStatus({ exchange }: { exchange: Pick<ExchangeFrame, "kind" | "status"> }) {
  if (exchange.kind === "notification") return null;
  if (exchange.status === "pending") return <StatusBadge status="running" label="Waiting" />;
  return exchange.status === "ok" ? (
    <StatusBadge status="succeeded" label="OK" />
  ) : (
    <StatusBadge status="failed" label="Error" />
  );
}

/** Every JSON-RPC message of the session, the handshake included, newest last. Its bodies are
 * fetched when an entry is opened. */
export function HistoryTab({ session }: { session: ExplorerSession }) {
  const [seq, setSeq] = useState<number | null>(null);
  const state = session.state;
  if (state.phase !== "open" && state.phase !== "ended") return null;
  const { exchanges, dropped } = session;
  const chosen = exchanges.find((e) => e.seq === seq) ?? null;

  return (
    <div className="flex flex-col gap-3">
      {dropped > 0 ? (
        <p role="status" className="text-meta text-foreground-secondary">
          Older entries were dropped: the History keeps 200 entries or 4 MB.
        </p>
      ) : null}
      {exchanges.length === 0 ? (
        <EmptyState icon={HistoryIcon} message="Nothing has been sent yet." />
      ) : (
        <MasterDetail
          chosen={seq}
          list={
            <Rows label="History">
              {exchanges.map((e) => (
                <Row key={e.seq} chosen={e.seq === seq} onChoose={() => setSeq(e.seq)}>
                  <span className="flex min-w-0 items-center justify-between gap-2">
                    <span className="truncate font-mono font-medium text-foreground">
                      {e.method}
                    </span>
                    <ExchangeStatus exchange={e} />
                  </span>
                  <span className="flex flex-wrap items-center gap-x-3">
                    <Direction from={e.direction} />
                    {e.ms !== null ? <Duration ms={e.ms} precise className="text-caption" /> : null}
                  </span>
                </Row>
              ))}
            </Rows>
          }
          detail={
            chosen ? (
              <Exchange
                key={chosen.seq}
                exchange={chosen}
                session={session}
                sessionRef={state.ref}
              />
            ) : (
              <p className="text-meta text-foreground-secondary">
                Choose an entry to see what was sent and received.
              </p>
            )
          }
        />
      )}
    </div>
  );
}

function Exchange({
  exchange,
  session,
  sessionRef,
}: {
  exchange: ExchangeFrame;
  session: ExplorerSession;
  sessionRef: SessionRef;
}) {
  // An entry that was still waiting is fetched again once it is answered.
  const detail = useQuery({
    queryKey: ["explorer", sessionRef.sessionId, "exchange", exchange.seq, exchange.status],
    queryFn: async () => {
      try {
        return await getExchange(sessionRef, exchange.seq);
      } catch (err) {
        session.failed(err);
        throw err;
      }
    },
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  const gone = detail.error instanceof ApiError && detail.error.status === 404;

  return (
    <Panel
      title={<span className="font-mono">{exchange.method}</span>}
      actions={<ExchangeStatus exchange={exchange} />}
    >
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-foreground-secondary">
        <Direction from={exchange.direction} />
        <RelativeTime iso={exchange.at} clock />
        {exchange.ms !== null ? <Duration ms={exchange.ms} precise /> : null}
        <span>
          {numberFormat().format(exchange.request_bytes)} B sent,{" "}
          {numberFormat().format(exchange.response_bytes)} B received
        </span>
        {exchange.error_code !== null ? <span>Error {exchange.error_code}</span> : null}
      </p>
      {detail.isError ? (
        gone ? (
          <p className="text-meta text-foreground-secondary">
            This entry is no longer kept, or the session has ended.
          </p>
        ) : (
          <ErrorState message={detail.error.message} onRetry={() => void detail.refetch()} />
        )
      ) : !detail.data ? (
        <LoadingState rows={3} label="Loading the messages…" />
      ) : (
        <>
          <Body label="Request" value={detail.data.request} cut={detail.data.request_cut} />
          {detail.data.kind === "request" ? (
            <Body label="Response" value={detail.data.response} cut={detail.data.response_cut} />
          ) : null}
        </>
      )}
    </Panel>
  );
}

export function Body({ label, value, cut }: { label: string; value: unknown; cut: boolean }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Label>{label}</Label>
      {value === null || value === undefined ? (
        <p className="text-meta text-foreground-secondary">None yet.</p>
      ) : (
        <JsonView value={value} openDepth={2} />
      )}
      {cut ? (
        <p className="text-meta text-foreground-secondary">
          Cut: only the first 256 KB of this message is kept.
        </p>
      ) : null}
    </div>
  );
}

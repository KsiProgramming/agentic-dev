import { BellIcon } from "lucide-react";

import { RelativeTime } from "@/components/display";
import { EmptyState } from "@/components/states";

import { Body } from "./history-tab";
import { Panel } from "./parts";
import type { ExplorerSession } from "./use-explorer-session";

/** What the server sent on its own, in order. */
export function NotificationsTab({
  session,
  offered,
}: {
  session: ExplorerSession;
  /** Whether there was a stream when the session started. */
  offered: boolean;
}) {
  const { notifications, stream } = session;
  return (
    <div className="flex flex-col gap-3">
      {stream === false ? (
        <p role="status" className="text-meta text-foreground-secondary">
          {offered
            ? "The server's notification stream was lost"
            : "This server gives no notification stream"}
          : only notifications it sends while answering a request are shown here.
        </p>
      ) : null}
      {notifications.length === 0 ? (
        <EmptyState
          icon={BellIcon}
          message="No notifications yet."
          description="List changes, log messages and progress appear here as they arrive."
        />
      ) : (
        notifications.map((n) => (
          <Panel
            key={n.seq}
            title={<span className="font-mono">{n.method}</span>}
            actions={
              <span className="text-meta text-foreground-secondary">
                <RelativeTime iso={n.at} clock />
              </span>
            }
          >
            <Body label="Message" value={n.message} cut={n.message_cut} />
          </Panel>
        ))
      )}
    </div>
  );
}

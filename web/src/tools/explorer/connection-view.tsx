"use client";

import { PlugIcon, PlugZapIcon, RotateCwIcon, SearchXIcon, UnplugIcon } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";

import { apiBaseUrl } from "@/api/client";
import { failure } from "@/api/errors";
import { Duration } from "@/components/display";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useWorkspaceId } from "@/workspace";

import { useToolConnections, type ToolConnection } from "../api";
import { pingSession } from "./api";
import { HistoryTab } from "./history-tab";
import { NotificationsTab } from "./notifications-tab";
import { OverviewTab } from "./overview-tab";
import { NotOffered } from "./parts";
import { PromptsTab } from "./prompts-tab";
import { ResourcesTab } from "./resources-tab";
import { ToolsTab } from "./tools-tab";
import { END_TEXT, useExplorerSession, type ExplorerSession } from "./use-explorer-session";

const BACK = (
  <Button asChild variant="outline">
    <Link href="/tools?tab=connections">Back to connections</Link>
  </Button>
);

/** `/tools/connections/[id]` (15.8): explore what an MCP connection's server offers. */
export function ConnectionView({
  connectionId,
  workspaceId: given,
  baseUrl = apiBaseUrl(),
}: {
  connectionId: string;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const workspaceId = useWorkspaceId(given);
  const connections = useToolConnections(workspaceId, baseUrl);
  const connection = connections.data?.find((c) => c.connection_id === connectionId);
  const title = <span className="font-mono break-all">{connectionId}</span>;

  if (connections.isError) {
    return (
      <>
        <PageHeader title={title} description="A connection to a server your tools call." />
        <ErrorState
          message={connections.error.message}
          onRetry={() => void connections.refetch()}
        />
      </>
    );
  }
  if (!connections.data) {
    return (
      <>
        <PageHeader title={title} description="A connection to a server your tools call." />
        <LoadingState rows={4} label="Loading the connection…" />
      </>
    );
  }
  if (!connection) {
    return (
      <>
        <PageHeader title={title} description="A connection to a server your tools call." />
        <EmptyState
          icon={SearchXIcon}
          message="Unknown connection"
          description={`This workspace has no connection called ${connectionId}.`}
          action={BACK}
        />
      </>
    );
  }
  if (connection.kind !== "mcp") {
    return (
      <>
        <PageHeader title={connection.name} description={connection.base_url} />
        <EmptyState
          icon={PlugIcon}
          message="Only MCP servers can be explored."
          description="This is an HTTP connection: it has no tools, resources or prompts to list."
          action={BACK}
        />
      </>
    );
  }
  return <Explorer connection={connection} workspaceId={workspaceId} baseUrl={baseUrl} />;
}

function Explorer({
  connection,
  workspaceId,
  baseUrl,
}: {
  connection: ToolConnection;
  workspaceId: string;
  baseUrl: string;
}) {
  const session = useExplorerSession(workspaceId, connection.connection_id, baseUrl);
  const { state } = session;
  const [tab, setTab] = useState("overview");
  const header = (tabs?: ReactNode) => (
    <PageHeader
      title={connection.name}
      description={<span className="font-mono break-all">{connection.base_url}</span>}
      actions={<Actions session={session} />}
      tabs={tabs}
    />
  );

  if (state.phase === "connecting") {
    return (
      <>
        {header()}
        <LoadingState rows={5} label="Connecting to the server…" />
      </>
    );
  }
  if (state.phase === "failed") {
    return (
      <>
        {header()}
        <ErrorState message={state.message} onRetry={session.reconnect} />
      </>
    );
  }

  const { info } = state;
  const offered = info.capabilities;
  const count = (n: number) => <span className="font-normal text-muted-foreground">{n}</span>;
  // The panes stay mounted, so a result or a chosen row is still there on coming back.
  const pane = (value: string, content: ReactNode) => (
    <TabsContent value={value} forceMount className="data-[state=inactive]:hidden">
      {content}
    </TabsContent>
  );

  return (
    <Tabs value={tab} onValueChange={setTab} className="gap-4">
      {header(
        <TabsList aria-label="What the server offers">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="tools">Tools</TabsTrigger>
          <TabsTrigger value="resources">Resources</TabsTrigger>
          <TabsTrigger value="prompts">Prompts</TabsTrigger>
          <TabsTrigger value="history">History {count(session.exchanges.length)}</TabsTrigger>
          <TabsTrigger value="notifications">
            Notifications {count(session.notifications.length)}
          </TabsTrigger>
        </TabsList>,
      )}
      {state.phase === "ended" ? (
        <Alert role="status">
          <PlugZapIcon aria-hidden="true" />
          <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
            <span>The session has ended. {END_TEXT[state.reason] ?? state.reason}</span>
            <Button type="button" variant="outline" onClick={session.reconnect}>
              <RotateCwIcon aria-hidden="true" data-icon="inline-start" />
              Reconnect
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {pane("overview", <OverviewTab info={info} stream={session.stream} />)}
      {pane(
        "tools",
        offered.tools ? (
          <ToolsTab
            session={session}
            connectionUrl={connection.base_url}
            active={tab === "tools"}
          />
        ) : (
          <NotOffered what="tools" />
        ),
      )}
      {pane(
        "resources",
        offered.resources ? (
          <ResourcesTab session={session} active={tab === "resources"} />
        ) : (
          <NotOffered what="resources" />
        ),
      )}
      {pane(
        "prompts",
        offered.prompts ? (
          <PromptsTab session={session} active={tab === "prompts"} />
        ) : (
          <NotOffered what="prompts" />
        ),
      )}
      {pane("history", <HistoryTab session={session} />)}
      <TabsContent value="notifications">
        <NotificationsTab session={session} offered={info.notification_stream} />
      </TabsContent>
    </Tabs>
  );
}

/** Ping with what it measured, and Disconnect or Reconnect. */
function Actions({ session }: { session: ExplorerSession }) {
  const { state } = session;
  const ref = state.phase === "open" ? state.ref : null;
  const ping = useMutation({
    mutationFn: async () => pingSession(ref!),
    onError: session.failed,
  });
  if (state.phase === "connecting") return null;
  if (!ref) {
    return (
      <Button type="button" variant="outline" onClick={session.reconnect}>
        <RotateCwIcon aria-hidden="true" data-icon="inline-start" />
        Reconnect
      </Button>
    );
  }
  const answer = ping.data;
  return (
    <>
      <p role="status" className="text-meta text-foreground-secondary">
        {ping.isError ? (
          failure(ping.error)
        ) : answer ? (
          answer.ok ? (
            <>
              <span className="font-mono">{answer.method}</span> answered in{" "}
              <Duration ms={answer.ms} precise />
            </>
          ) : (
            <>
              <span className="font-mono">{answer.method}</span> failed
              {answer.code ? ` (${answer.code})` : null}
            </>
          )
        ) : null}
      </p>
      <Button
        type="button"
        variant="outline"
        disabled={ping.isPending}
        onClick={() => ping.mutate()}
      >
        {ping.isPending ? "Pinging…" : "Ping"}
      </Button>
      <Button type="button" variant="outline" onClick={session.disconnect}>
        <UnplugIcon aria-hidden="true" data-icon="inline-start" />
        Disconnect
      </Button>
    </>
  );
}

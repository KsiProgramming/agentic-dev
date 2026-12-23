"use client";

import { CompassIcon, PlusIcon, SparklesIcon, WrenchIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DefinitionDraftSheet } from "@/definitions/draft-sheet";
import { DefinitionDraftsList } from "@/definitions/drafts-list";
import { draftHref } from "@/definitions/status";
import { useNow } from "@/runs/use-now";
import { useWorkspaceId } from "@/workspace";

import { AddConnectionDialog } from "./add-connection-dialog";
import { useTools, type NewConnection } from "./api";
import { ConnectionsView } from "./connections-view";
import { NewToolSheet } from "./new-tool-sheet";
import { ToolsList } from "./tools-list";

type Tab = "tools" | "connections";

/**
 * The Tools section (15.7): the workspace's own tools and the connections they call, as two
 * page tabs (`?tab=connections`). "New tool" (also `?new=1`) opens the definition sheet and
 * lands on the new tool's page; "Add connection" belongs to the Connections tab. "Explore MCP
 * server" (15.8, also `?explore=1`) is on both tabs: it opens the same dialog with MCP
 * preselected. A saved MCP connection opens its explorer.
 */
export function ToolsView({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const tab: Tab = searchParams.get("tab") === "connections" ? "connections" : "tools";
  const newTool = searchParams.get("new") === "1";
  const explore = searchParams.get("explore") === "1";
  const drafting = searchParams.get("draft") === "1";
  const [addingConnection, setAddingConnection] = useState(false);
  const tools = useTools(workspaceId, baseUrl);
  const items = tools.data ?? [];
  const now = useNow(60_000, items.length > 0);

  const go = (query: string) =>
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  const tabQuery = tab === "connections" ? "tab=connections" : "";
  const openNew = () => go("new=1");
  const closeNew = () => go(tabQuery);
  const openExplore = () => go(tabQuery ? `${tabQuery}&explore=1` : "explore=1");
  const closeConnection = () => {
    setAddingConnection(false);
    if (explore) go(tabQuery);
  };
  const added = (connection: NewConnection) => {
    if (connection.kind !== "mcp") return closeConnection();
    setAddingConnection(false);
    // Back from the explorer goes to the connections, not to an open dialog.
    window.history.replaceState(null, "", `${pathname}?tab=connections`);
    router.push(`/tools/connections/${encodeURIComponent(connection.connection_id)}`);
  };

  const newToolButton = (
    <Button type="button" onClick={openNew}>
      <PlusIcon aria-hidden="true" data-icon="inline-start" />
      New tool
    </Button>
  );

  return (
    <Tabs
      value={tab}
      onValueChange={(next) => go(next === "connections" ? "tab=connections" : "")}
      className="w-full gap-6"
    >
      <PageHeader
        title="Tools"
        description="Tools your agents call on your own services, each with a version you publish."
        actions={
          <>
            <Button type="button" variant="outline" onClick={openExplore}>
              <CompassIcon aria-hidden="true" data-icon="inline-start" />
              Explore MCP server
            </Button>
            {tab === "connections" ? (
              <Button type="button" onClick={() => setAddingConnection(true)}>
                <PlusIcon aria-hidden="true" data-icon="inline-start" />
                Add connection
              </Button>
            ) : (
              <>
                <Button type="button" variant="outline" onClick={() => go("draft=1")}>
                  <SparklesIcon aria-hidden="true" data-icon="inline-start" />
                  Draft from a file
                </Button>
                {newToolButton}
              </>
            )}
          </>
        }
        tabs={
          <TabsList aria-label="Tools sections">
            <TabsTrigger value="tools">Tools</TabsTrigger>
            <TabsTrigger value="connections">Connections</TabsTrigger>
          </TabsList>
        }
      />
      <TabsContent value="tools" className="flex flex-col gap-6">
        {tools.isPending ? (
          <LoadingState rows={4} label="Loading tools…" />
        ) : tools.isError ? (
          <ErrorState message={tools.error.message} onRetry={() => void tools.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={WrenchIcon}
            message="No tools yet."
            description="Define a tool on one of your connections, test it, then publish it for agents."
            action={newToolButton}
          />
        ) : (
          <ToolsList tools={items} now={now} />
        )}
        {tools.isSuccess ? (
          <DefinitionDraftsList workspaceId={workspaceId} baseUrl={baseUrl} kind="tool" />
        ) : null}
      </TabsContent>
      <TabsContent value="connections">
        <ConnectionsView
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          onAdd={() => setAddingConnection(true)}
        />
      </TabsContent>
      <AddConnectionDialog
        open={addingConnection || explore}
        onOpenChange={(next) => (next ? undefined : closeConnection())}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        kind={explore ? "mcp" : "http"}
        onAdded={added}
      />
      <DefinitionDraftSheet
        open={drafting}
        onOpenChange={(next) => (next ? undefined : closeNew())}
        kind="tool"
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        onStarted={(draft) => router.push(draftHref(draft.kind, draft.id))}
      />
      <NewToolSheet
        open={newTool}
        onOpenChange={(next) => (next ? undefined : closeNew())}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        onCreated={(version) => router.push(`/tools/${encodeURIComponent(version.tool_id)}`)}
      />
    </Tabs>
  );
}

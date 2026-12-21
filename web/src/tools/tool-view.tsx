"use client";

import { FlaskConicalIcon, PlusIcon, SearchXIcon, SendIcon } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { ApiError } from "@/api/errors";
import { RelativeTime } from "@/components/display";
import { JsonView } from "@/components/json-view";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useWorkspaceId } from "@/workspace";

import { useToolVersions, type ToolVersion } from "./api";
import { DefinitionSheet } from "./definition-form";
import { LEGS } from "./legs";
import { PublishDialog } from "./publish-dialog";
import { TestPanel } from "./test-panel";
import { VersionList } from "./version-list";

/** The tool page (15.7): its versions, the selected version's definition, a test and publishing. */
export function ToolView({
  toolId,
  workspaceId: given,
  baseUrl,
}: {
  toolId: string;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const workspaceId = useWorkspaceId(given);
  const versions = useToolVersions(workspaceId, toolId, baseUrl);
  const [selected, setSelected] = useState<number | null>(null);
  const [tab, setTab] = useState("definition");
  const [tested, setTested] = useState<ReadonlySet<number>>(new Set());
  const [formOpen, setFormOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);

  const items = versions.data ?? [];
  const latest = items.reduce<ToolVersion | null>(
    (best, v) => (best === null || v.version > best.version ? v : best),
    null,
  );
  const current = items.find((v) => v.version === selected) ?? latest;
  const title = <span className="font-mono break-all">custom.{toolId}</span>;

  if (versions.isError) {
    const unknown = versions.error instanceof ApiError && versions.error.status === 404;
    return (
      <>
        <PageHeader title={title} description="A tool your agents can call." />
        {unknown ? (
          <EmptyState
            icon={SearchXIcon}
            message="Unknown tool"
            description={`This workspace has no tool called custom.${toolId}.`}
            action={
              <Button asChild variant="outline">
                <Link href="/tools">Back to tools</Link>
              </Button>
            }
          />
        ) : (
          <ErrorState message={versions.error.message} onRetry={() => void versions.refetch()} />
        )}
      </>
    );
  }
  if (!current) {
    return (
      <>
        <PageHeader title={title} description="A tool your agents can call." />
        <LoadingState rows={5} label="Loading the tool…" />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={title}
        description="A tool your agents can call. Versions never change: edit by saving a new one."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" variant="outline" onClick={() => setFormOpen(true)}>
              <PlusIcon aria-hidden="true" data-icon="inline-start" />
              New version
            </Button>
            <Button type="button" variant="outline" onClick={() => setTab("test")}>
              <FlaskConicalIcon aria-hidden="true" data-icon="inline-start" />
              Test
            </Button>
            <Button
              type="button"
              disabled={current.published_at !== null}
              onClick={() => setPublishOpen(true)}
            >
              <SendIcon aria-hidden="true" data-icon="inline-start" />
              Publish
            </Button>
          </div>
        }
      />
      <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <section aria-labelledby="versions-title" className="flex min-w-0 flex-col gap-2">
          <h2 id="versions-title" className="text-caption font-medium text-muted-foreground">
            Versions
          </h2>
          <VersionList versions={items} selected={current.version} onSelect={setSelected} />
        </section>
        <section aria-label={`Version ${current.version}`} className="flex min-w-0 flex-col gap-4">
          <Tabs value={tab} onValueChange={setTab} className="gap-4">
            <TabsList aria-label="Version">
              <TabsTrigger value="definition">Definition</TabsTrigger>
              <TabsTrigger value="test">Test</TabsTrigger>
            </TabsList>
            <TabsContent value="definition">
              <VersionDefinition version={current} />
            </TabsContent>
            <TabsContent value="test">
              <TestPanel
                key={current.version}
                workspaceId={workspaceId}
                baseUrl={baseUrl}
                version={current}
                onTested={(n) => setTested((prev) => new Set(prev).add(n))}
              />
            </TabsContent>
          </Tabs>
        </section>
      </div>
      <DefinitionSheet
        open={formOpen}
        onOpenChange={setFormOpen}
        title={`New version of custom.${toolId}`}
        description={`Starts from version ${current.version}. Saving stores a new draft; version ${current.version} stays as it is.`}
        mode={{ kind: "version", toolId, from: current }}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        onSaved={(saved) => {
          setFormOpen(false);
          setSelected(saved.version);
          setTab("definition");
        }}
      />
      <PublishDialog
        open={publishOpen}
        onOpenChange={setPublishOpen}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        toolId={toolId}
        version={current.version}
        tested={tested.has(current.version)}
        onPublished={() => undefined}
      />
    </>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <dt className="text-caption font-medium text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-body text-foreground">{children}</dd>
    </div>
  );
}

/** A version, read-only. Every value is shown as text; the schemas as JSON. */
export function VersionDefinition({ version }: { version: ToolVersion }) {
  const { endpoint } = version;
  return (
    <div className="flex flex-col gap-5" data-testid="version-definition">
      <p className="flex flex-wrap items-center gap-2 text-meta text-foreground-secondary">
        <Badge variant="outline" className="text-foreground">
          {version.published_at !== null ? "Published" : "Draft"}
        </Badge>
        {version.published_at ? (
          <RelativeTime iso={version.published_at} prefix="Published " />
        ) : null}
        <RelativeTime iso={version.created_at} prefix="Saved " />
      </p>
      <dl className="grid gap-4 sm:grid-cols-2">
        <Row label="Connection">
          <span className="flex flex-wrap items-center gap-x-2">
            <span className="font-mono">{endpoint.connection_id}</span>
            <span className="text-foreground-secondary">
              {endpoint.kind === "mcp" ? "MCP" : "HTTP"}
            </span>
          </span>
          <span className="font-mono text-meta break-all text-foreground-secondary">
            {endpoint.base_url}
          </span>
        </Row>
        {version.path !== null ? (
          <Row label="Path">
            <span className="font-mono break-all">{version.path}</span>
          </Row>
        ) : (
          <Row label="Server tool">
            <span className="font-mono break-all">{version.remote_tool}</span>
          </Row>
        )}
        <Row label="Description">
          <span className="break-words whitespace-pre-wrap">{version.description}</span>
        </Row>
        <Row label="Timeout">{version.timeout_s} s</Row>
        <Row label="Writes">{version.writes ? "Yes" : "No"}</Row>
        <Row label="Legs">
          <span className="flex flex-wrap items-center gap-1">
            {LEGS.filter((leg) => version[leg.key]).map((leg) => (
              <Badge key={leg.key} variant="outline" className="h-5 text-muted-foreground">
                {leg.label}
              </Badge>
            ))}
            {LEGS.every((leg) => !version[leg.key]) ? (
              <span className="text-foreground-secondary">None</span>
            ) : null}
          </span>
        </Row>
      </dl>
      <div className="flex flex-col gap-2">
        <h3 className="text-caption font-medium text-muted-foreground">Input schema</h3>
        <JsonView value={version.input_schema} openDepth={1} />
      </div>
      <div className="flex flex-col gap-2">
        <h3 className="text-caption font-medium text-muted-foreground">Output schema</h3>
        {version.output_schema ? (
          <JsonView value={version.output_schema} openDepth={1} />
        ) : (
          <p className="text-meta text-foreground-secondary">None.</p>
        )}
      </div>
    </div>
  );
}

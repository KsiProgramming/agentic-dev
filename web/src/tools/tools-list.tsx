"use client";

import { WrenchIcon } from "lucide-react";
import Link from "next/link";
import { useId } from "react";

import { RelativeTime } from "@/components/display";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ToolLegs } from "@/workflows/form/tool-legs";

import type { ToolSummary } from "./api";

export const toolHref = (toolId: string) => `/tools/${encodeURIComponent(toolId)}`;

/** The tool's legs as the badges the side panel shows (neutral, never coloured). */
function Legs({ tool }: { tool: ToolSummary }) {
  const id = useId();
  const none = !tool.reads_private && !tool.reads_untrusted && !tool.sends_out;
  if (none) return <span className="text-caption text-muted-foreground">None</span>;
  return (
    <ToolLegs
      id={id}
      tool={{
        name: `custom.${tool.tool_id}`,
        description: tool.description,
        reads_private: tool.reads_private,
        reads_untrusted: tool.reads_untrusted,
        sends_out: tool.sends_out,
      }}
    />
  );
}

/** "v3" and, apart, whether a version is published (the latest may be a newer draft). */
function Versions({ tool }: { tool: ToolSummary }) {
  const published = tool.published_version;
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="tabular-nums">v{tool.latest_version}</span>
      {published === null ? (
        <Badge variant="secondary">Draft</Badge>
      ) : (
        <span className="text-caption text-foreground-secondary">
          Published <span className="tabular-nums">v{published}</span>
        </span>
      )}
    </span>
  );
}

/** `custom.<id>` in full, linking to the tool: a slug people choose and read, so it is not cut to
 * 8 characters like a generated id (the same call as the workflows list). */
function ToolLink({ tool }: { tool: ToolSummary }) {
  return (
    <Link
      href={toolHref(tool.tool_id)}
      className="min-w-0 truncate font-mono text-meta text-foreground hover:underline"
    >
      custom.{tool.tool_id}
    </Link>
  );
}

function Writes({ tool }: { tool: ToolSummary }) {
  return tool.writes ? (
    <Badge variant="outline" className="text-muted-foreground">
      Writes
    </Badge>
  ) : null;
}

function Description({ tool }: { tool: ToolSummary }) {
  return (
    <span className="line-clamp-2 text-meta text-foreground-secondary">{tool.description}</span>
  );
}

function ToolsTable({ tools, now }: { tools: ToolSummary[]; now?: number }) {
  return (
    <Table aria-label="Tools">
      <TableHeader>
        <TableRow>
          <TableHead className="w-64">Tool</TableHead>
          <TableHead>Description</TableHead>
          <TableHead className="w-36">Connection</TableHead>
          <TableHead className="w-44">Version</TableHead>
          <TableHead className="w-56">Legs</TableHead>
          <TableHead className="w-28">Updated</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {tools.map((tool) => (
          <TableRow key={tool.tool_id} data-tool-id={tool.tool_id}>
            <TableCell>
              <span className="flex flex-wrap items-center gap-2">
                <ToolLink tool={tool} />
                <Writes tool={tool} />
              </span>
            </TableCell>
            <TableCell className="max-w-0 whitespace-normal">
              <Description tool={tool} />
            </TableCell>
            <TableCell className="max-w-36 truncate font-mono text-caption text-foreground-secondary">
              {tool.connection_id}
            </TableCell>
            <TableCell className="text-foreground-secondary">
              <Versions tool={tool} />
            </TableCell>
            <TableCell className="whitespace-normal">
              <Legs tool={tool} />
            </TableCell>
            <TableCell className="text-foreground-secondary">
              <RelativeTime iso={tool.updated_at} now={now} focusable={false} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function ToolCard({ tool, now }: { tool: ToolSummary; now?: number }) {
  return (
    <Card size="sm" data-tool-id={tool.tool_id} className="gap-2 px-3">
      <span className="flex flex-wrap items-center gap-2">
        <WrenchIcon aria-hidden="true" className="size-4 text-foreground-secondary" />
        <ToolLink tool={tool} />
        <Writes tool={tool} />
      </span>
      <Description tool={tool} />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-foreground-secondary">
        <span className="max-w-full truncate font-mono">{tool.connection_id}</span>
        <Versions tool={tool} />
        <RelativeTime iso={tool.updated_at} now={now} focusable={false} />
      </div>
      <Legs tool={tool} />
    </Card>
  );
}

/** The workspace's tools: a table from `md`, cards below. */
export function ToolsList({ tools, now }: { tools: ToolSummary[]; now?: number }) {
  return (
    <>
      <div className="hidden md:block">
        <ToolsTable tools={tools} now={now} />
      </div>
      <ul aria-label="Tools" className="flex flex-col gap-2 md:hidden">
        {tools.map((tool) => (
          <li key={tool.tool_id}>
            <ToolCard tool={tool} now={now} />
          </li>
        ))}
      </ul>
    </>
  );
}

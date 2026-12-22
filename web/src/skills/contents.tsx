"use client";

import { ChevronRightIcon, FileTextIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import { TruncatedPath } from "@/components/display";
import { UntrustedMarkdown } from "@/components/markdown";
import { ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import { useSkillFile, type SkillVersion } from "./api";
import { fileSize } from "./file-size";

export const isMarkdown = (path: string) => /\.(md|markdown)$/i.test(path);

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-2">
      <h2 className="text-caption font-medium text-muted-foreground">{title}</h2>
      {children}
    </section>
  );
}

export function ToolNames({ tools }: { tools: readonly string[] }) {
  if (tools.length === 0) return <p className="text-meta text-foreground-secondary">None.</p>;
  return (
    <ul aria-label="Needed tools" className="flex flex-wrap gap-1">
      {tools.map((tool) => (
        <li key={tool}>
          <Badge variant="outline" className="font-mono text-foreground">
            {tool}
          </Badge>
        </li>
      ))}
    </ul>
  );
}

/** A file of a skill: Markdown sanitised (anything else in it shown as the text it is), every
 * other file as text. Loaded when opened. */
function FileText({
  workspaceId,
  baseUrl,
  version,
  path,
}: {
  workspaceId: string;
  baseUrl?: string;
  version: SkillVersion;
  path: string;
}) {
  const file = useSkillFile(workspaceId, version.skill_id, version.version, path, baseUrl);
  if (file.isPending) return <LoadingState label="Loading the file…" />;
  if (file.isError) {
    return <ErrorState message={file.error.message} onRetry={() => void file.refetch()} />;
  }
  if (isMarkdown(path)) return <UntrustedMarkdown text={file.data} htmlAsText />;
  return (
    <pre className="max-h-96 overflow-auto rounded-md border bg-surface-subtle p-3 font-mono text-caption break-words whitespace-pre-wrap">
      {file.data}
    </pre>
  );
}

function Files({
  workspaceId,
  baseUrl,
  version,
}: {
  workspaceId: string;
  baseUrl?: string;
  version: SkillVersion;
}) {
  const [open, setOpen] = useState<string | null>(null);
  if (version.files.length === 0) {
    return <p className="text-meta text-foreground-secondary">No files besides SKILL.md.</p>;
  }
  return (
    <ul
      aria-label="Files"
      className="flex min-w-0 flex-col divide-y divide-divider rounded-lg border"
    >
      {version.files.map((file) => (
        <li key={file.path} className="min-w-0">
          <button
            type="button"
            aria-expanded={open === file.path}
            onClick={() => setOpen(open === file.path ? null : file.path)}
            className="flex w-full min-w-0 items-center gap-2 px-3 py-2 text-left outline-none hover:bg-surface-subtle focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            <ChevronRightIcon
              aria-hidden="true"
              className={cn("size-3.5 shrink-0 opacity-60", open === file.path && "rotate-90")}
            />
            <FileTextIcon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1">
              <TruncatedPath path={file.path} />
            </span>
            <span className="shrink-0 text-caption text-foreground-secondary tabular-nums">
              {fileSize(file.size)}
            </span>
          </button>
          {open === file.path ? (
            <div className="min-w-0 border-t p-3">
              <FileText
                workspaceId={workspaceId}
                baseUrl={baseUrl}
                version={version}
                path={file.path}
              />
            </div>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** What one version holds, read-only. Every value is the team's text, shown as text or as
 * sanitised Markdown: what the author cannot see here would still reach the agent. */
export function Contents({
  workspaceId,
  baseUrl,
  version,
}: {
  workspaceId: string;
  baseUrl?: string;
  version: SkillVersion;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-5" data-testid="skill-contents">
      <Section title="Description">
        <p className="max-w-prose text-body break-words">{version.description}</p>
      </Section>
      <Section title="Needed tools">
        <ToolNames tools={version.tools} />
      </Section>
      <Section title="Instructions">
        <div className="min-w-0 rounded-lg border p-4">
          <UntrustedMarkdown text={version.body} htmlAsText />
        </div>
      </Section>
      <Section title="Files">
        <Files workspaceId={workspaceId} baseUrl={baseUrl} version={version} />
        <p className="text-caption text-muted-foreground">
          Scripts are stored and copied for agents to read. They are never run.
        </p>
      </Section>
    </div>
  );
}

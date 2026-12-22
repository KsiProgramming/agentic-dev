"use client";

import { FileUpIcon, FolderUpIcon, LoaderCircleIcon } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { failure } from "@/api/errors";
import { TruncatedPath } from "@/components/display";
import { ErrorState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";

import { useImportSkill, useSkillVersions, type SkillVersion } from "./api";
import { readSkillFiles, type SkillBundle } from "./read-files";
import { PartError, refusalOf, type Refusal } from "./refusal";
import { fileSize } from "./file-size";
import { ToolsChecklist } from "./tools-checklist";

function FileRows({ bundle }: { bundle: SkillBundle }) {
  const rows = [
    ...(bundle.skillMd ? [{ path: "SKILL.md", note: fileSize(bundle.skillMd.size) }] : []),
    ...bundle.files.map((f) => ({ path: f.path, note: fileSize(f.size) })),
  ];
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {rows.length > 0 ? (
        <ul aria-label="Files to import" className="flex flex-col divide-y divide-divider">
          {rows.map((row) => (
            <li key={row.path} className="flex min-w-0 items-center justify-between gap-3 py-1">
              <TruncatedPath path={row.path} />
              <span className="shrink-0 text-caption text-foreground-secondary tabular-nums">
                {row.note}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {bundle.leftOut.length > 0 ? (
        <p className="min-w-0 text-caption break-words text-muted-foreground">
          Left out: <span className="font-mono">{bundle.leftOut.join(", ")}</span>
        </p>
      ) : null}
      {bundle.refused.length > 0 ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>
            <p>These cannot be imported. Remove them from the folder and choose it again.</p>
            <ul aria-label="Refused files" className="mt-1">
              {bundle.refused.map((r) => (
                <li key={r.path} className="break-all">
                  <span className="font-mono">{r.path}</span>: {r.reason}
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}

function ImportForm({
  workspaceId,
  baseUrl,
  skillId,
  onImported,
  onCancel,
}: {
  workspaceId: string;
  baseUrl?: string;
  /** Set to import a new version of this skill. */
  skillId: string | null;
  onImported: (version: SkillVersion) => void;
  onCancel: () => void;
}) {
  const [bundle, setBundle] = useState<SkillBundle | null>(null);
  const [reading, setReading] = useState(false);
  // Null until the person touches the list: a new version starts from the previous one's.
  const [chosen, setChosen] = useState<string[] | null>(null);
  const [target, setTarget] = useState(skillId);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const picks = useRef(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const save = useImportSkill(workspaceId, baseUrl);
  const previous = useSkillVersions(workspaceId, target ?? "", baseUrl, target !== null);
  const tools = chosen ?? previous.data?.[0]?.tools ?? [];

  async function pick(list: FileList | null) {
    if (!list || list.length === 0) return;
    const ticket = ++picks.current;
    const files = Array.from(list);
    setRefusal(null);
    setReading(true);
    try {
      const next = await readSkillFiles(files);
      if (ticket === picks.current) setBundle(next);
    } catch (err) {
      if (ticket === picks.current) {
        setBundle(null);
        setRefusal({ part: "form", message: failure(err), existing: null });
      }
    } finally {
      if (ticket === picks.current) setReading(false);
    }
  }

  async function send(to: string | null) {
    if (!bundle?.skillMd) return;
    setRefusal(null);
    try {
      const version = await save.mutateAsync({
        skillId: to,
        body: {
          skill_md: bundle.skillMd.content,
          files: bundle.files.map(({ path, content }) => ({ path, content })),
          tools,
        },
      });
      toast.success(`Imported version ${version.version} of ${version.skill_id}`);
      onImported(version);
    } catch (err) {
      setRefusal(refusalOf(err));
    }
  }

  const ready = !!bundle?.skillMd && !bundle.problem && bundle.refused.length === 0 && !reading;
  // The tools of the previous version are still on their way: sending now would drop them.
  const waiting = target !== null && chosen === null && !previous.isSuccess;

  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
        <div className="flex flex-col gap-2">
          <p className="text-meta text-foreground-secondary">
            Choose one <span className="font-mono">SKILL.md</span>, or a folder that holds one. A
            folder keeps the paths of its files. Scripts are stored and never run.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" onClick={() => fileInput.current?.click()}>
              <FileUpIcon aria-hidden="true" data-icon="inline-start" />
              Choose a SKILL.md
            </Button>
            <Button type="button" variant="outline" onClick={() => folderInput.current?.click()}>
              <FolderUpIcon aria-hidden="true" data-icon="inline-start" />
              Choose a folder
            </Button>
          </div>
          <input
            ref={fileInput}
            type="file"
            accept=".md"
            className="sr-only"
            tabIndex={-1}
            aria-label="SKILL.md file"
            onChange={(e) => void pick(e.target.files)}
          />
          <input
            ref={folderInput}
            type="file"
            className="sr-only"
            tabIndex={-1}
            aria-label="Skill folder"
            // Not in React's types: every browser we support picks a folder with it.
            {...{ webkitdirectory: "" }}
            onChange={(e) => void pick(e.target.files)}
          />
          {reading ? (
            <p role="status" className="text-meta text-foreground-secondary">
              Reading the files…
            </p>
          ) : null}
          {bundle?.problem ? (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{bundle.problem}</AlertDescription>
            </Alert>
          ) : null}
          {bundle && !bundle.problem ? <FileRows bundle={bundle} /> : null}
          <PartError refusal={refusal} part="skill_md" />
          {refusal?.existing ? (
            <Button
              type="button"
              variant="outline"
              className="self-start"
              disabled={save.isPending}
              onClick={() => {
                setTarget(refusal.existing);
                setRefusal(null);
              }}
            >
              Import as a new version
            </Button>
          ) : null}
          <PartError refusal={refusal} part="files" />
          {target !== null && skillId === null ? (
            <p role="status" className="text-meta text-foreground-secondary">
              Importing as the next version of <span className="font-mono">{target}</span>. Check
              the tools below, then import.
            </p>
          ) : null}
        </div>
        {target !== null && chosen === null && previous.isError ? (
          <ErrorState
            message={`${previous.error.message}. The tools of the previous version are not known.`}
            onRetry={() => void previous.refetch()}
          />
        ) : null}
        <ToolsChecklist
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          value={tools}
          onChange={setChosen}
          error={refusal?.part === "tools" ? refusal.message : undefined}
        />
        <PartError refusal={refusal} part="form" />
      </div>
      <SheetFooter className="flex-row justify-end gap-2 border-t">
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          disabled={!ready || waiting || save.isPending}
          onClick={() => void send(target)}
        >
          {save.isPending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : null}
          {target === null ? "Import skill" : "Import version"}
        </Button>
      </SheetFooter>
    </>
  );
}

/** "Import skill", and "Import new version" on a skill's page (`skillId`). */
export function ImportSheet({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  skillId = null,
  onImported,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  skillId?: string | null;
  onImported: (version: SkillVersion) => void;
}) {
  const wide = useMediaQuery(MD_UP);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        size="md"
        className="gap-0 data-[side=bottom]:h-svh"
        data-testid="import-sheet"
      >
        <SheetHeader className="border-b">
          <SheetTitle>{skillId ? `Import a new version of ${skillId}` : "Import skill"}</SheetTitle>
          <SheetDescription>
            It starts as a draft. Read it, then publish it for workflows to use.
          </SheetDescription>
        </SheetHeader>
        {open ? (
          <ImportForm
            workspaceId={workspaceId}
            baseUrl={baseUrl}
            skillId={skillId}
            onImported={onImported}
            onCancel={() => onOpenChange(false)}
          />
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

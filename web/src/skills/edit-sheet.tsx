"use client";

import { ChevronRightIcon, LoaderCircleIcon, PlusIcon, XIcon } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";

import { TruncatedPath } from "@/components/display";
import { UntrustedMarkdown } from "@/components/markdown";
import { ErrorState, LoadingState } from "@/components/states";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";
import { cn } from "@/lib/utils";

import { useImportSkill, useSkillFiles, type SkillVersion } from "./api";
import { composeSkillMd } from "./compose-skill-md";
import { PartError, refusalOf, type Refusal } from "./refusal";
import { ToolsChecklist } from "./tools-checklist";

interface EditedFile {
  key: number;
  path: string;
  content: string;
}

interface Fields {
  description: string;
  body: string;
  tools: string[];
  files: EditedFile[];
}

function EditForm({
  workspaceId,
  baseUrl,
  from,
  initial,
  onDirty,
  onSaved,
  onCancel,
}: {
  workspaceId: string;
  baseUrl?: string;
  from: SkillVersion;
  initial: Fields;
  onDirty: (dirty: boolean) => void;
  onSaved: (version: SkillVersion) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [fields, setFields] = useState(initial);
  const [open, setOpen] = useState<number | null>(null);
  const [next, setNext] = useState(initial.files.length);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const save = useImportSkill(workspaceId, baseUrl);

  function change(patch: Partial<Fields>) {
    const changed = { ...fields, ...patch };
    setFields(changed);
    onDirty(JSON.stringify(changed) !== JSON.stringify(initial));
  }
  const changeFile = (key: number, patch: Partial<EditedFile>) =>
    change({ files: fields.files.map((f) => (f.key === key ? { ...f, ...patch } : f)) });

  async function send() {
    setRefusal(null);
    try {
      const saved = await save.mutateAsync({
        skillId: from.skill_id,
        body: {
          skill_md: composeSkillMd({
            name: from.name,
            description: fields.description,
            body: fields.body,
          }),
          files: fields.files.map(({ path, content }) => ({ path, content })),
          tools: fields.tools,
        },
      });
      toast.success(`Saved version ${saved.version} of ${saved.skill_id}`);
      onSaved(saved);
    } catch (err) {
      setRefusal(refusalOf(err));
    }
  }

  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-name`}>Name</Label>
          <Input id={`${id}-name`} value={from.name} readOnly disabled className="font-mono" />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-description`}>Description</Label>
          <Textarea
            id={`${id}-description`}
            value={fields.description}
            rows={2}
            onChange={(e) => change({ description: e.target.value })}
          />
          <p className="text-caption text-muted-foreground">
            What it does and when to use it: an agent reads this to decide whether to load it.
          </p>
        </div>
        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor={`${id}-body`}>Instructions</Label>
          <Tabs defaultValue="write" className="gap-2">
            <TabsList variant="segmented" aria-label="Instructions view">
              <TabsTrigger value="write">Write</TabsTrigger>
              <TabsTrigger value="preview">Preview</TabsTrigger>
            </TabsList>
            <TabsContent value="write">
              <Textarea
                id={`${id}-body`}
                value={fields.body}
                rows={12}
                className="max-h-96 font-mono text-caption"
                onChange={(e) => change({ body: e.target.value })}
              />
            </TabsContent>
            <TabsContent value="preview">
              <div className="max-h-96 min-w-0 overflow-auto rounded-md border p-3">
                <UntrustedMarkdown text={fields.body} htmlAsText />
              </div>
            </TabsContent>
          </Tabs>
        </div>
        <PartError refusal={refusal} part="skill_md" />
        <ToolsChecklist
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          value={fields.tools}
          onChange={(tools) => change({ tools })}
          error={refusal?.part === "tools" ? refusal.message : undefined}
        />
        <section aria-labelledby={`${id}-files`} className="flex min-w-0 flex-col gap-2">
          <h3 id={`${id}-files`} className="text-meta font-medium">
            Files
          </h3>
          {fields.files.length > 0 ? (
            <ul aria-label="Skill files" className="flex min-w-0 flex-col gap-1">
              {fields.files.map((file) => (
                <li key={file.key} className="min-w-0 rounded-lg border">
                  <div className="flex min-w-0 items-center gap-1 px-2 py-1">
                    <button
                      type="button"
                      aria-expanded={open === file.key}
                      onClick={() => setOpen(open === file.key ? null : file.key)}
                      className="flex min-w-0 flex-1 items-center gap-2 rounded-md py-1 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                    >
                      <ChevronRightIcon
                        aria-hidden="true"
                        className={cn(
                          "size-3.5 shrink-0 opacity-60",
                          open === file.key && "rotate-90",
                        )}
                      />
                      <span className="min-w-0">
                        {file.path ? <TruncatedPath path={file.path} /> : "New file"}
                      </span>
                    </button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Remove ${file.path || "the new file"}`}
                      onClick={() => change({ files: fields.files.filter((f) => f !== file) })}
                    >
                      <XIcon aria-hidden="true" />
                    </Button>
                  </div>
                  {open === file.key ? (
                    <div className="flex min-w-0 flex-col gap-2 border-t p-2">
                      <Label htmlFor={`${id}-path-${file.key}`}>Path</Label>
                      <Input
                        id={`${id}-path-${file.key}`}
                        value={file.path}
                        placeholder="references/notes.md"
                        className="font-mono"
                        onChange={(e) => changeFile(file.key, { path: e.target.value })}
                      />
                      <Label htmlFor={`${id}-content-${file.key}`}>Content</Label>
                      <Textarea
                        id={`${id}-content-${file.key}`}
                        value={file.content}
                        rows={8}
                        className="max-h-96 font-mono text-caption"
                        onChange={(e) => changeFile(file.key, { content: e.target.value })}
                      />
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-meta text-foreground-secondary">No files besides SKILL.md.</p>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="self-start"
            onClick={() => {
              setNext(next + 1);
              setOpen(next);
              change({ files: [...fields.files, { key: next, path: "", content: "" }] });
            }}
          >
            <PlusIcon aria-hidden="true" data-icon="inline-start" />
            Add file
          </Button>
          <PartError refusal={refusal} part="files" />
        </section>
        <PartError refusal={refusal} part="form" />
      </div>
      <SheetFooter className="flex-row justify-end gap-2 border-t">
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="button" disabled={save.isPending} onClick={() => void send()}>
          {save.isPending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : null}
          Save as new version
        </Button>
      </SheetFooter>
    </>
  );
}

/** Loads every file of the version before the form starts, so that a save never drops one. */
function Loaded({
  workspaceId,
  baseUrl,
  from,
  ...form
}: {
  workspaceId: string;
  baseUrl?: string;
  from: SkillVersion;
  onDirty: (dirty: boolean) => void;
  onSaved: (version: SkillVersion) => void;
  onCancel: () => void;
}) {
  const files = useSkillFiles(
    workspaceId,
    from.skill_id,
    from.files.map((f) => ({ version: from.version, path: f.path })),
    baseUrl,
  );
  const failed = files.find((f) => f.isError);
  if (failed || files.some((f) => f.data === undefined)) {
    return (
      <>
        <div className="min-h-0 flex-1 p-4">
          {failed ? (
            <ErrorState
              message={`${failed.error.message}. Saving now would drop a file.`}
              onRetry={() => files.forEach((f) => void (f.isError && f.refetch()))}
            />
          ) : (
            <LoadingState rows={6} label="Loading the files…" />
          )}
        </div>
        <SheetFooter className="flex-row justify-end gap-2 border-t">
          <Button type="button" variant="ghost" onClick={form.onCancel}>
            Cancel
          </Button>
          <Button type="button" disabled>
            Save as new version
          </Button>
        </SheetFooter>
      </>
    );
  }
  return (
    <EditForm
      workspaceId={workspaceId}
      baseUrl={baseUrl}
      from={from}
      initial={{
        description: from.description,
        body: from.body,
        tools: from.tools,
        files: from.files.map((f, i) => ({ key: i, path: f.path, content: files[i]!.data! })),
      }}
      {...form}
    />
  );
}

/** "Edit as new version": the selected version's fields and files, saved as the next version.
 * Nothing is changed in place; closing with changes asks first. */
export function EditSheet({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  from,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  from: SkillVersion;
  onSaved: (version: SkillVersion) => void;
}) {
  const wide = useMediaQuery(MD_UP);
  const [dirty, setDirty] = useState(false);
  const [asking, setAsking] = useState(false);

  const close = () => {
    setDirty(false);
    setAsking(false);
    onOpenChange(false);
  };
  const request = (next: boolean) => {
    if (next) return onOpenChange(true);
    if (dirty) return setAsking(true);
    close();
  };

  return (
    <>
      <Sheet open={open} onOpenChange={request}>
        <SheetContent
          side={wide ? "right" : "bottom"}
          size="lg"
          className="gap-0 data-[side=bottom]:h-svh"
          data-testid="edit-sheet"
        >
          <SheetHeader className="border-b">
            <SheetTitle>Edit {from.skill_id} as a new version</SheetTitle>
            <SheetDescription>
              Starts from version {from.version}. Saving stores a new draft; version {from.version}{" "}
              stays as it is.
            </SheetDescription>
          </SheetHeader>
          {open ? (
            <Loaded
              key={from.version}
              workspaceId={workspaceId}
              baseUrl={baseUrl}
              from={from}
              onDirty={setDirty}
              onSaved={(saved) => {
                close();
                onSaved(saved);
              }}
              onCancel={() => request(false)}
            />
          ) : null}
        </SheetContent>
      </Sheet>
      <AlertDialog open={asking} onOpenChange={setAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Discard your changes?</AlertDialogTitle>
            <AlertDialogDescription>
              What you edited has not been saved as a version.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep editing</AlertDialogCancel>
            <AlertDialogAction onClick={close}>Discard</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

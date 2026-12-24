"use client";

import {
  CircleAlertIcon,
  CircleCheckIcon,
  CircleDashedIcon,
  CircleXIcon,
  LoaderCircleIcon,
  PencilLineIcon,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useId, useRef, useState } from "react";
import { toast } from "sonner";

import { ApiError, failure } from "@/api/errors";
import { RelativeTime } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import { Badge } from "@/components/ui/badge";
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

import {
  useAddPromptVersion,
  useCreatePrompt,
  usePromptCapture,
  type PromptCapture,
  type PromptVersion,
} from "./api";
import { PromptDiff, promptChanges } from "./diff";
import { promptHref } from "./links";
import { PublishPromptDialog } from "./publish";
import {
  PROMPT_DESCRIPTION_MAX,
  PROMPT_ID_PATTERN,
  PROMPT_TEXT_CAP,
  SAMPLE_MAX,
  slotCount,
  slotOf,
  splitSlots,
  suggestedId,
} from "./text";

type Argument = PromptCapture["arguments"][number];

/** What became of each argument's marker, in words: an icon and a colour are never alone. */
const STATUS: Record<Argument["status"], { label: string; icon: LucideIcon; about: string }> = {
  placed: {
    label: "Slot placed",
    icon: CircleCheckIcon,
    about: "The marker came back, so the text holds its slot.",
  },
  not_found: {
    label: "Not found",
    icon: CircleDashedIcon,
    about: "The marker did not come back. Place the slot by hand if the text should use it.",
  },
  sample: {
    label: "Sample sent",
    icon: PencilLineIcon,
    about: "Your sample value was sent. Replace it in the text with the slot.",
  },
  refused: {
    label: "Refused",
    icon: CircleXIcon,
    about: "The server refused the marker. Give a sample value and capture again.",
  },
};

interface Target {
  workspaceId: string;
  baseUrl?: string;
  connectionId: string;
  /** The prompt's name on the server. */
  promptName: string;
  /** "Capture again": the version to compare with; the save is that prompt's next version. */
  base?: PromptVersion;
}

/** "Publish as team prompt" and "Capture again" (15.9): the server renders the prompt once, the
 * person reads and edits the text and saves it as a draft. Nothing is saved on its own, and
 * closing with changes asks first. */
export function CaptureSheet({
  open,
  onOpenChange,
  onSaved,
  ...target
}: Target & {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** With `base`: the saved draft, once the sheet has closed. */
  onSaved?: (version: PromptVersion) => void;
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
  const { base, promptName } = target;

  return (
    <>
      <Sheet open={open} onOpenChange={request}>
        <SheetContent
          side={wide ? "right" : "bottom"}
          size="lg"
          className="gap-0 data-[side=bottom]:h-svh"
          data-testid="capture-sheet"
        >
          <SheetHeader>
            <SheetTitle className="break-all">
              {base ? `Capture ${base.prompt_id} again` : `Publish ${promptName} as a team prompt`}
            </SheetTitle>
            <SheetDescription>
              The server renders the prompt once, with a marker in place of each argument. Check the
              text before you save it: text that depends on an argument&apos;s value is not
              captured.
            </SheetDescription>
          </SheetHeader>
          {open ? (
            <Capture
              {...target}
              onDirty={setDirty}
              onCancel={() => request(false)}
              onClose={close}
              onSaved={(version) => {
                setDirty(false);
                if (!base) return;
                close();
                onSaved?.(version);
              }}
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

interface Handlers {
  onDirty: (dirty: boolean) => void;
  onCancel: () => void;
  onClose: () => void;
  onSaved: (version: PromptVersion) => void;
}

function Cancel({ onCancel }: { onCancel: () => void }) {
  return (
    <SheetFooter className="flex-row justify-end gap-2">
      <Button type="button" variant="ghost" onClick={onCancel}>
        Cancel
      </Button>
    </SheetFooter>
  );
}

/** Asks for the rendering, and holds the sample values between two asks. */
function Capture({ onDirty, onCancel, onClose, onSaved, ...target }: Target & Handlers) {
  const [samples, setSamples] = useState<{ sent: Record<string, string>; attempt: number }>({
    sent: {},
    attempt: 0,
  });
  const [typed, setTyped] = useState<Record<string, string>>({});
  // A new rendering replaces what was edited, so it is asked first.
  const [edited, setEdited] = useState(false);
  const [replacing, setReplacing] = useState(false);
  const capture = usePromptCapture(
    target.workspaceId,
    {
      connectionId: target.connectionId,
      prompt: target.promptName,
      samples: samples.sent,
      attempt: samples.attempt,
    },
    target.baseUrl,
  );

  if (capture.isError) {
    return (
      <>
        <div className="min-h-0 flex-1 p-4">
          <ErrorState message={failure(capture.error)} onRetry={() => void capture.refetch()} />
        </div>
        <Cancel onCancel={onCancel} />
      </>
    );
  }
  if (!capture.data) {
    return (
      <>
        <div className="min-h-0 flex-1 p-4">
          <LoadingState rows={6} label="Capturing the prompt…" />
        </div>
        <Cancel onCancel={onCancel} />
      </>
    );
  }
  const again = () => {
    const sent = Object.fromEntries(Object.entries(typed).filter(([, value]) => value !== ""));
    setEdited(false);
    onDirty(false);
    setSamples((s) => ({ sent, attempt: s.attempt + 1 }));
  };
  const sampling = (
    <Samples
      capture={capture.data}
      typed={typed}
      onType={(name, value) => setTyped((t) => ({ ...t, [name]: value }))}
      onCapture={() => (edited ? setReplacing(true) : again())}
    />
  );
  if (capture.data.refusal) {
    return (
      <>
        <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
          <Alert variant="destructive" role="alert">
            <CircleAlertIcon aria-hidden="true" />
            <AlertDescription className="break-words">
              The server would not render the prompt ({capture.data.refusal.code}):{" "}
              {capture.data.refusal.message}
            </AlertDescription>
          </Alert>
          <Report args={capture.data.arguments} text={null} />
          {sampling}
        </div>
        <Cancel onCancel={onCancel} />
      </>
    );
  }
  return (
    <>
      <Review
        key={capture.dataUpdatedAt}
        {...target}
        capture={capture.data}
        samples={samples.sent}
        sampling={sampling}
        onDirty={(dirty) => {
          setEdited(dirty);
          onDirty(dirty);
        }}
        onCancel={onCancel}
        onClose={onClose}
        onSaved={onSaved}
      />
      <AlertDialog open={replacing} onOpenChange={setReplacing}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Capture again?</AlertDialogTitle>
            <AlertDialogDescription>
              The new rendering replaces the id, description and text you edited.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep editing</AlertDialogCancel>
            <AlertDialogAction onClick={again}>Capture again</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

/** One line per argument: what became of its marker and, once there is a text, how often the
 * text holds its slot now. */
function Report({ args, text }: { args: Argument[]; text: string | null }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-2">
      <h3 id={id} className="text-meta font-medium">
        Arguments
      </h3>
      {args.length === 0 ? (
        <p className="text-meta text-foreground-secondary">The prompt takes no arguments.</p>
      ) : (
        <ul
          aria-label="Arguments"
          className="flex min-w-0 flex-col divide-y divide-divider rounded-lg border"
        >
          {args.map((arg) => {
            const status = STATUS[arg.status];
            const count = text === null ? null : slotCount(text, arg.name);
            return (
              <li key={arg.name} data-argument={arg.name} className="flex flex-col gap-1 p-3">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-medium break-all">{arg.name}</span>
                  <span className="text-caption text-muted-foreground">
                    {arg.required ? "Required" : "Optional"}
                  </span>
                  <Badge variant="outline" className="text-foreground">
                    <status.icon aria-hidden="true" />
                    {status.label}
                  </Badge>
                </span>
                {arg.description ? (
                  <span className="break-words text-foreground-secondary">{arg.description}</span>
                ) : null}
                <span className="text-foreground-secondary">{status.about}</span>
                {count === null ? null : (
                  <span className="text-foreground-secondary">
                    {count === 0
                      ? "Not in the text now."
                      : count === 1
                        ? "In the text once."
                        : `In the text ${count} times.`}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Sample values for the arguments a server would not take a marker for: all of them after a
 * refusal (the server rendered nothing), else those a sample was already sent for. */
function Samples({
  capture,
  typed,
  onType,
  onCapture,
}: {
  capture: PromptCapture;
  typed: Record<string, string>;
  onType: (name: string, value: string) => void;
  onCapture: () => void;
}) {
  const id = useId();
  const args = capture.refusal
    ? capture.arguments
    : capture.arguments.filter((a) => a.status === "sample");
  if (args.length === 0) return null;
  return (
    <form
      aria-label="Sample values"
      noValidate
      className="flex min-w-0 flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onCapture();
      }}
    >
      <h3 className="text-meta font-medium">Sample values</h3>
      <p className="text-foreground-secondary">
        A sample is sent to the server in place of the marker. An argument left empty gets a marker
        {capture.refusal ? "." : ", and capturing again replaces the text below."}
      </p>
      {args.map((arg) => (
        <div key={arg.name} className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-${arg.name}`}>Sample value for {arg.name}</Label>
          <Input
            id={`${id}-${arg.name}`}
            autoComplete="off"
            maxLength={SAMPLE_MAX}
            value={Object.hasOwn(typed, arg.name) ? typed[arg.name] : ""}
            onChange={(e) => onType(arg.name, e.target.value)}
          />
        </div>
      ))}
      <Button type="submit" variant="outline" className="self-start">
        Capture again with samples
      </Button>
    </form>
  );
}

function Omitted({ omitted }: { omitted: PromptCapture["omitted"] }) {
  const id = useId();
  if (omitted.length === 0) return null;
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-2">
      <h3 id={id} className="text-meta font-medium">
        Left out
      </h3>
      <p className="text-foreground-secondary">
        Only text is copied. These parts of the prompt are not in it:
      </p>
      <ul aria-label="Left out" className="flex flex-col gap-1">
        {omitted.map((part, i) => (
          <li key={i} className="break-all">
            <span className="font-mono">{part.type}</span>
            {part.uri ? <span className="font-mono"> {part.uri}</span> : null}
            {part.mime_type ? ` (${part.mime_type})` : null}, from the {part.role} message
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The captured text, to read, edit and save. */
function Review({
  workspaceId,
  baseUrl,
  connectionId,
  promptName,
  base,
  capture,
  samples,
  sampling,
  onDirty,
  onCancel,
  onClose,
  onSaved,
}: Target &
  Handlers & {
    capture: PromptCapture;
    samples: Record<string, string>;
    sampling: React.ReactNode;
  }) {
  const id = useId();
  const initial = {
    id: suggestedId(promptName),
    description: (base?.description ?? capture.description ?? "").slice(0, PROMPT_DESCRIPTION_MAX),
    text: capture.text,
  };
  const [fields, setFields] = useState(initial);
  const [attempted, setAttempted] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [saved, setSaved] = useState<PromptVersion | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  // Where the cursor was last; until the text was touched, a slot goes at its end.
  const selection = useRef<[number, number] | null>(null);
  const create = useCreatePrompt(workspaceId, baseUrl);
  const add = useAddPromptVersion(workspaceId, baseUrl);
  const save = base ? add : create;

  const names = capture.arguments.map((a) => a.name);
  const content = {
    description: fields.description.trim(),
    text: fields.text,
    arguments: capture.arguments.map(({ name, description, required }) => ({
      name,
      description,
      required,
    })),
    source: { connection: connectionId, prompt: promptName, captured_at: capture.captured_at },
  };
  const errors = {
    id:
      base || PROMPT_ID_PATTERN.test(fields.id)
        ? null
        : "Use lowercase letters, digits and hyphens, at most 64, starting with a letter or digit.",
    description: content.description ? null : "Say what the prompt is for.",
    text: !fields.text.trim()
      ? "The text is empty."
      : [...fields.text].length > PROMPT_TEXT_CAP
        ? `The text is longer than ${PROMPT_TEXT_CAP} characters.`
        : null,
  };
  const invalid = Object.values(errors).some(Boolean);
  const exists = save.error instanceof ApiError && save.error.code === "prompt_exists";
  const unchanged = base ? promptChanges(base, content).length === 0 : false;

  function change(patch: Partial<typeof fields>) {
    const next = { ...fields, ...patch };
    setFields(next);
    if (save.isError) save.reset();
    onDirty(JSON.stringify(next) !== JSON.stringify(initial));
  }

  function insert(name: string) {
    const slot = slotOf(name);
    const [start, end] = selection.current ?? [fields.text.length, fields.text.length];
    change({ text: fields.text.slice(0, start) + slot + fields.text.slice(end) });
    const after = start + slot.length;
    selection.current = [after, after];
    requestAnimationFrame(() => {
      area.current?.focus();
      area.current?.setSelectionRange(after, after);
    });
  }

  function remember() {
    const box = area.current;
    if (box) selection.current = [box.selectionStart, box.selectionEnd];
  }

  async function send() {
    setAttempted(true);
    if (invalid) return;
    try {
      const version = base
        ? await add.mutateAsync({ promptId: base.prompt_id, body: content })
        : await create.mutateAsync({ id: fields.id, ...content });
      toast.success(`Saved version ${version.version} of ${version.prompt_id} as a draft`);
      setSaved(version);
      onSaved(version);
    } catch {
      // Shown from the mutation's error.
      setComparing(false);
    }
  }

  if (saved) return <Saved {...{ workspaceId, baseUrl, saved, onClose }} />;

  const problem = (key: keyof typeof errors) =>
    attempted && errors[key] ? (
      <p id={`${id}-${key}-error`} role="alert" className="text-status-failed">
        {errors[key]}
      </p>
    ) : null;
  const described = (key: keyof typeof errors) =>
    attempted && errors[key] ? `${id}-${key}-error` : undefined;

  if (comparing && base) {
    return (
      <>
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
          <h3 className="text-meta font-medium">Changes from version {base.version}</h3>
          <PromptDiff
            before={base}
            after={content}
            beforeName={`v${base.version}`}
            afterName="the new capture"
          />
        </div>
        <SheetFooter className="flex-row justify-end gap-2">
          <Button type="button" variant="ghost" onClick={() => setComparing(false)}>
            Back to editing
          </Button>
          <Button type="button" disabled={save.isPending || unchanged} onClick={() => void send()}>
            {save.isPending ? <Spinner /> : null}
            Save as draft
          </Button>
        </SheetFooter>
      </>
    );
  }

  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
        <p className="text-foreground-secondary">
          Captured <RelativeTime iso={capture.captured_at} /> from{" "}
          <span className="font-mono break-all">{connectionId}</span>.
        </p>
        <Report args={capture.arguments} text={fields.text} />
        {sampling}
        <div className="flex min-w-0 flex-col gap-1.5">
          <Label htmlFor={`${id}-text`}>Instructions</Label>
          <Tabs defaultValue="edit" className="gap-2">
            <TabsList variant="segmented" aria-label="Instructions view">
              <TabsTrigger value="edit">Edit</TabsTrigger>
              <TabsTrigger value="preview">Preview</TabsTrigger>
            </TabsList>
            <TabsContent value="edit" className="flex min-w-0 flex-col gap-2">
              <Textarea
                id={`${id}-text`}
                ref={area}
                value={fields.text}
                rows={12}
                className="max-h-96 font-mono text-caption"
                aria-invalid={(attempted && !!errors.text) || undefined}
                aria-describedby={described("text")}
                onSelect={remember}
                onBlur={remember}
                onChange={(e) => {
                  change({ text: e.target.value });
                  selection.current = [e.target.selectionStart, e.target.selectionEnd];
                }}
              />
              {names.length > 0 ? (
                <div
                  role="group"
                  aria-label="Place a slot"
                  className="flex flex-wrap items-center gap-2"
                >
                  <span className="text-foreground-secondary">
                    At the cursor, or over the selection:
                  </span>
                  {names.map((name) => (
                    <Button
                      key={name}
                      type="button"
                      variant="outline"
                      size="sm"
                      className="max-w-full font-mono"
                      onClick={() => insert(name)}
                    >
                      <span className="truncate">Insert {slotOf(name)}</span>
                    </Button>
                  ))}
                </div>
              ) : null}
            </TabsContent>
            <TabsContent value="preview">
              <Preview text={fields.text} names={names} samples={samples} />
            </TabsContent>
          </Tabs>
          {problem("text")}
        </div>
        <Omitted omitted={capture.omitted} />
        {base ? null : (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-id`}>Id</Label>
            <Input
              id={`${id}-id`}
              value={fields.id}
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
              aria-invalid={(attempted && !!errors.id) || exists || undefined}
              aria-describedby={described("id")}
              onChange={(e) => change({ id: e.target.value })}
            />
            {problem("id")}
          </div>
        )}
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${id}-description`}>Description</Label>
          <Textarea
            id={`${id}-description`}
            value={fields.description}
            rows={2}
            maxLength={PROMPT_DESCRIPTION_MAX}
            aria-invalid={(attempted && !!errors.description) || undefined}
            aria-describedby={described("description")}
            onChange={(e) => change({ description: e.target.value })}
          />
          {problem("description")}
        </div>
        {save.isError ? (
          <Alert variant="destructive" role="alert">
            <CircleAlertIcon aria-hidden="true" />
            <AlertDescription className="break-words">
              {failure(save.error)}{" "}
              {exists ? (
                <Link href={promptHref(fields.id)} className="underline">
                  Open {fields.id} to capture a new version of it
                </Link>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}
      </div>
      <SheetFooter className="flex-row justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        {base ? (
          <Button
            type="button"
            onClick={() => {
              setAttempted(true);
              if (!invalid) setComparing(true);
            }}
          >
            Review changes
          </Button>
        ) : (
          <Button type="button" disabled={save.isPending} onClick={() => void send()}>
            {save.isPending ? <Spinner /> : null}
            Save as draft
          </Button>
        )}
      </SheetFooter>
    </>
  );
}

function Spinner() {
  return (
    <LoaderCircleIcon
      aria-hidden="true"
      data-icon="inline-start"
      className="motion-safe:animate-spin"
    />
  );
}

/** The text as it will be saved, each slot marked. Server text: plain text, never markup. */
function Preview({
  text,
  names,
  samples,
}: {
  text: string;
  names: string[];
  samples: Record<string, string>;
}) {
  return (
    <div
      role="region"
      aria-label="Preview"
      tabIndex={0}
      className="max-h-96 min-w-0 overflow-auto rounded-md border bg-surface-subtle p-3 outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
    >
      <pre className="font-sans break-words whitespace-pre-wrap">
        {splitSlots(text, names).map((part, i) =>
          part.slot === null ? (
            part.text
          ) : (
            <mark
              key={i}
              title={
                Object.hasOwn(samples, part.slot) ? `Sample: ${samples[part.slot]}` : undefined
              }
              className="rounded-sm border border-border-strong bg-background px-1 font-mono text-foreground"
            >
              {part.text}
            </mark>
          ),
        )}
      </pre>
    </div>
  );
}

/** A new prompt's draft is saved: publishing it is offered, not done. */
function Saved({
  workspaceId,
  baseUrl,
  saved,
  onClose,
}: {
  workspaceId: string;
  baseUrl?: string;
  saved: PromptVersion;
  onClose: () => void;
}) {
  const [publishing, setPublishing] = useState(false);
  const [published, setPublished] = useState(false);
  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col items-start gap-3 overflow-y-auto p-4">
        <p role="status" className="break-words">
          {published
            ? `Version ${saved.version} of ${saved.prompt_id} is published.`
            : `Version ${saved.version} of ${saved.prompt_id} is saved as a draft. A workflow can use it once it is published.`}
        </p>
        <div className="flex flex-wrap gap-2">
          {published ? null : (
            <Button type="button" onClick={() => setPublishing(true)}>
              Publish v{saved.version}
            </Button>
          )}
          <Button asChild variant="outline">
            <Link href={promptHref(saved.prompt_id)}>Open the prompt</Link>
          </Button>
        </div>
      </div>
      <SheetFooter className="flex-row justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onClose}>
          Done
        </Button>
      </SheetFooter>
      <PublishPromptDialog
        open={publishing}
        onOpenChange={setPublishing}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        promptId={saved.prompt_id}
        version={saved.version}
        onPublished={() => setPublished(true)}
        onAlreadyPublished={() => setPublished(true)}
      />
    </>
  );
}

"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { CheckIcon, LoaderCircleIcon, PlayIcon, XIcon } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Duration, StatStrip, StatTile } from "@/components/display";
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
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import {
  FieldMessage,
  focusFirstError,
  focusFirstMentioned,
  SchemaFields,
} from "@/forms/schema-form/schema-fields";
import {
  defaultValues,
  mentionedFields,
  parseSchema,
  toParameters,
  toZod,
  type FieldSpec,
  type FormValues,
} from "@/forms/schema-form/schema";
import { formatSize } from "@/runs/artifacts/artifacts";

import { useTestToolVersion, type TestResult, type ToolVersion } from "./api";
import { ResultOutput } from "./result-output";

/**
 * Calls the endpoint of a saved version with arguments (15.7): a form drawn from its input
 * schema (15.8: one JSON field for a value the form cannot draw). A version that writes asks
 * first, and only then sends `write: true`. The answer is data from another system.
 */
export function TestPanel({
  workspaceId,
  baseUrl,
  version,
  onTested,
}: {
  workspaceId: string;
  baseUrl?: string;
  version: ToolVersion;
  /** Called with the version number once a test has been answered, in this session. */
  onTested: (version: number) => void;
}) {
  const test = useTestToolVersion(workspaceId, version.tool_id, baseUrl);
  const [pending, setPending] = useState<Record<string, unknown> | null>(null);
  const parsed = useMemo(
    () =>
      parseSchema(version.input_schema, {
        tool: true,
        english: true,
        about: version.description,
      }),
    [version.input_schema, version.description],
  );

  async function run(args: Record<string, unknown>, write: boolean) {
    try {
      await test.mutateAsync({ version: version.version, args, write });
      onTested(version.version);
    } catch {
      // Shown below from `test.error`.
    }
  }

  function request(args: Record<string, unknown>) {
    if (version.writes) setPending(args);
    else void run(args, false);
  }

  return (
    <div className="flex flex-col gap-4">
      {"fields" in parsed ? (
        <ArgumentsForm
          fields={parsed.fields}
          busy={test.isPending}
          onRun={request}
          answer={test.data}
        />
      ) : (
        <JsonArguments reason={parsed.error} busy={test.isPending} onRun={request} />
      )}
      {test.isError ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{test.error.message}</AlertDescription>
        </Alert>
      ) : null}
      {test.data ? <ResultView result={test.data} outputSchema={version.output_schema} /> : null}
      <AlertDialog
        open={pending !== null}
        onOpenChange={(open) => (open ? null : setPending(null))}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>This calls the endpoint for real</AlertDialogTitle>
            <AlertDialogDescription>
              custom.{version.tool_id} v{version.version} writes. Testing it changes something at{" "}
              {version.endpoint.base_url}.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                const args = pending;
                setPending(null);
                if (args) void run(args, true);
              }}
            >
              Run test
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function RunButton({
  busy,
  label,
  disabled,
}: {
  busy: boolean;
  label: string;
  disabled?: boolean;
}) {
  return (
    <div>
      <Button type="submit" disabled={busy || disabled}>
        {busy ? (
          <LoaderCircleIcon aria-hidden="true" data-icon="inline-start" className="animate-spin" />
        ) : (
          <PlayIcon aria-hidden="true" data-icon="inline-start" />
        )}
        {busy ? "Running…" : label}
      </Button>
    </div>
  );
}

/** The arguments of a call, drawn from its input schema (also the explorer's "Try", 15.8). */
export function ArgumentsForm({
  fields,
  busy,
  onRun,
  runLabel = "Run test",
  disabled,
  answer,
}: {
  fields: FieldSpec[];
  busy: boolean;
  onRun: (args: Record<string, unknown>) => void;
  runLabel?: string;
  disabled?: boolean;
  /** The last run's answer: the fields its error names are marked until the next run. */
  answer?: TestResult;
}) {
  const box = useRef<HTMLFormElement>(null);
  const [dismissed, setDismissed] = useState<TestResult>();
  const mentioned = useMemo(() => {
    // Arguments the schema refused were never sent: that message is ours, not the server's.
    if (!answer || answer === dismissed || answer.ok || !answer.input_valid) return undefined;
    return new Set(mentionedFields(fields, answer.text));
  }, [answer, dismissed, fields]);
  useEffect(() => {
    if (mentioned?.size) focusFirstMentioned(box.current);
  }, [mentioned]);
  // The form's values live under `args`.
  const schema = useMemo(() => z.object({ args: toZod(fields) }), [fields]);
  const form = useForm<{ args: FormValues }>({
    resolver: zodResolver(schema),
    defaultValues: { args: defaultValues(fields) },
    shouldFocusError: false,
  });
  return (
    <form
      ref={box}
      noValidate
      className="flex flex-col gap-4"
      onSubmit={form.handleSubmit(
        (values) => onRun(toParameters(fields, values.args)),
        (_, event) => {
          setDismissed(answer);
          focusFirstError(event?.target as HTMLElement);
        },
      )}
    >
      {fields.length === 0 ? (
        <p className="text-meta text-foreground-secondary">This tool takes no arguments.</p>
      ) : (
        <SchemaFields
          fields={fields}
          control={form.control}
          prefix="args"
          disabled={busy}
          mentioned={mentioned}
        />
      )}
      <RunButton busy={busy} label={runLabel} disabled={disabled} />
    </form>
  );
}

export function JsonArguments({
  reason,
  busy,
  onRun,
  runLabel = "Run test",
  disabled,
}: {
  reason: string;
  busy: boolean;
  onRun: (args: Record<string, unknown>) => void;
  runLabel?: string;
  disabled?: boolean;
}) {
  const id = useId();
  const [text, setText] = useState("{}");
  const [error, setError] = useState<string | null>(null);
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        let parsed: unknown;
        try {
          parsed = JSON.parse(text);
        } catch {
          setError("This is not valid JSON.");
          return;
        }
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
          setError("The arguments must be a JSON object.");
          return;
        }
        setError(null);
        onRun(parsed as Record<string, unknown>);
      }}
    >
      <p className="text-meta text-foreground-secondary">
        The arguments are typed as JSON: the form cannot draw this schema ({reason}).
      </p>
      <Field data-invalid={error ? true : undefined}>
        <FieldLabel htmlFor={id}>Arguments (JSON)</FieldLabel>
        <Textarea
          id={id}
          rows={6}
          spellCheck={false}
          value={text}
          className="font-mono"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          onChange={(e) => setText(e.target.value)}
        />
        {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
      </Field>
      <RunButton busy={busy} label={runLabel} disabled={disabled} />
    </form>
  );
}

function Check({ ok, children }: { ok: boolean; children: ReactNode }) {
  const Icon = ok ? CheckIcon : XIcon;
  return (
    <li className="flex items-start gap-2 text-body text-foreground">
      <Icon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-foreground-secondary" />
      <span className="min-w-0 break-words">{children}</span>
    </li>
  );
}

/** The answer of a test. `text` and `data` come from the endpoint: text and JSON, nothing else. */
export function ResultView({
  result,
  outputSchema,
}: {
  result: TestResult;
  outputSchema?: unknown;
}) {
  const status = result.status === null ? "No status" : `HTTP ${result.status}`;
  return (
    <section aria-label="Test result" className="flex flex-col gap-4" data-testid="test-result">
      <p className="flex items-center gap-2 text-section font-semibold text-foreground">
        {result.ok ? (
          <CheckIcon aria-hidden="true" className="size-4" />
        ) : (
          <XIcon aria-hidden="true" className="size-4" />
        )}
        {result.ok ? "The call succeeded" : "The call failed"}
        {result.code ? (
          <span className="font-mono text-body font-normal">{result.code}</span>
        ) : null}
      </p>
      <StatStrip columns={4}>
        <StatTile label="Status" value={status} />
        <StatTile label="Took" value={<Duration ms={result.ms} />} />
        <StatTile label="Sent" value={formatSize(result.bytes_out)} />
        <StatTile label="Received" value={formatSize(result.bytes_in)} />
      </StatStrip>
      <div className="flex flex-col gap-2">
        <h4 className="text-caption font-medium text-muted-foreground">Output</h4>
        <ResultOutput
          text={result.text}
          data={result.data}
          schema={outputSchema}
          failed={!result.ok}
        />
      </div>
      <div className="flex flex-col gap-2">
        <h4 className="text-caption font-medium text-muted-foreground">Schema checks</h4>
        <ul className="flex flex-col gap-1.5">
          <Check ok={result.input_valid}>
            {result.input_valid
              ? "The arguments match the input schema."
              : `The arguments do not match the input schema: ${result.input_problem ?? "no reason given"}`}
          </Check>
          <Check ok={!result.output_checked || result.output_valid === true}>
            {!result.output_checked
              ? (result.output_problem ?? "No output schema, so the answer was not checked.")
              : result.output_valid
                ? "The answer matches the output schema."
                : `The answer does not match the output schema: ${result.output_problem ?? "no reason given"}`}
          </Check>
        </ul>
      </div>
    </section>
  );
}

"use client";

import { CheckIcon, CopyIcon } from "lucide-react";
import { useState } from "react";

import { DataView, holdsTable } from "@/components/data-view";
import { JsonView, parseJson, TextView } from "@/components/json-view";
import { UntrustedMarkdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

type View = "rendered" | "json";

/** The view last chosen: the next result on the page opens in it. */
let chosen: View = "rendered";

/** A page of HTML or XML: Markdown would drop its tags and show next to nothing. */
const MARKUP =
  /^\s*<(!doctype|!--|\?xml|(?!https?:|mailto:|details[\s>]|br[\s/>])[a-z][\w:.-]*(\s|\/|>))/i;

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

interface Answer {
  /** The text to show, or null when it is only the data as JSON. */
  text: string | null;
  data: unknown;
}

/** A failure's data that only says again what its message says. */
function repeats(text: string, data: unknown): boolean {
  if (typeof data !== "object" || data === null || Object.keys(data).join() !== "error")
    return false;
  const error = (data as { error: { message?: unknown } | null }).error;
  const message = error?.message;
  return typeof message === "string" && message !== "" && text.includes(message);
}

function answerOf(text: string, data: unknown): Answer {
  const structured = data !== null && data !== undefined;
  const parsed = parseJson(text);
  // A server that wraps one value sends it as `{ result: ... }`.
  const wraps = (value: unknown) =>
    typeof data === "object" &&
    data !== null &&
    Object.keys(data).join() === "result" &&
    same((data as { result: unknown }).result, value);
  if (parsed === undefined) {
    // A first block that repeats the data as JSON, with a note from the server after it.
    const [head = "", ...rest] = text.split("\n");
    const first = structured && rest.length > 0 ? parseJson(head) : undefined;
    if (first !== undefined && (same(first, data) || wraps(first))) {
      const note = rest.join("\n").replace(/^(?:[ \t]*\r?\n)+/, "");
      return { text: note.trimEnd() || null, data };
    }
    // Data that only wraps the text adds nothing, and as text it is drawn as Markdown.
    if (text.trim() !== "" && wraps(text)) return { text, data: undefined };
    return { text: text.trim() === "" ? null : text, data: structured ? data : undefined };
  }
  // Text that is JSON is data. A server that wraps a list sends it as `{ result: [...] }`.
  if (!structured) return { text: null, data: parsed };
  return { text: same(parsed, data) || wraps(parsed) ? null : text, data };
}

function Text({ text }: { text: string }) {
  if (parseJson(text) !== undefined) return <DataView value={parseJson(text)} />;
  if (MARKUP.test(text)) {
    return (
      <pre className="max-h-96 overflow-auto rounded-md border border-border bg-surface-subtle p-3 font-mono text-meta break-words whitespace-pre-wrap text-foreground">
        {text}
      </pre>
    );
  }
  return <UntrustedMarkdown text={text} htmlAsText document />;
}

/**
 * A tool's answer in two views: Rendered (the text as Markdown, the data as fields and tables) and
 * JSON (what was received). The answer is data from another system: text only.
 */
export function ResultOutput({
  text,
  data,
  schema,
  failed,
}: {
  text: string;
  data: unknown;
  schema?: unknown;
  /** The call failed: its message is enough to read, and its data is in the JSON view. */
  failed?: boolean;
}) {
  const [view, setView] = useState<View>(chosen);
  const answer: Answer =
    failed && repeats(text, data) ? { text, data: undefined } : answerOf(text, data);
  const empty = answer.text === null && answer.data === undefined;
  if (empty) {
    return <p className="text-meta text-foreground-secondary">The server sent nothing back.</p>;
  }
  const json = data !== null && data !== undefined ? data : parseJson(text);
  // A table says it better than the same rows written out, so the table comes first.
  const tableFirst =
    !failed && answer.text !== null && answer.data !== undefined && holdsTable(answer.data);
  return (
    <Tabs
      value={view}
      onValueChange={(next) => {
        chosen = next as View;
        setView(chosen);
      }}
      className="min-w-0 gap-3"
    >
      <TabsList>
        <TabsTrigger value="rendered">Rendered</TabsTrigger>
        <TabsTrigger value="json">JSON</TabsTrigger>
      </TabsList>
      <TabsContent value="rendered" className="flex min-w-0 flex-col gap-3">
        <div className="flex justify-end">
          <Copy
            text={[
              answer.text,
              answer.data === undefined ? null : JSON.stringify(answer.data, null, 2),
            ]
              .filter((part) => part !== null)
              .join("\n\n")}
            label="Copy the answer"
          />
        </div>
        {tableFirst ? (
          <>
            <DataView value={answer.data} schema={schema} />
            <details className="min-w-0 rounded-md border border-border px-3 py-1.5">
              <summary className="min-h-6 cursor-pointer rounded-sm text-meta font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">
                The server&apos;s text
              </summary>
              <div className="min-w-0 pt-2">
                <Text text={answer.text!} />
              </div>
            </details>
          </>
        ) : (
          <>
            {answer.text !== null ? <Text text={answer.text} /> : null}
            {answer.data !== undefined ? (
              <>
                {answer.text !== null ? (
                  <p className="border-t border-divider pt-3 text-caption font-medium text-muted-foreground">
                    Data
                  </p>
                ) : null}
                <DataView value={answer.data} schema={schema} />
              </>
            ) : null}
          </>
        )}
      </TabsContent>
      <TabsContent value="json" className="flex min-w-0 flex-col gap-2">
        {json !== undefined ? (
          <JsonView value={json} openDepth={2} />
        ) : (
          <>
            <p className="text-meta text-foreground-secondary">
              The server sent no JSON. This is its text.
            </p>
            <TextView text={text} label="text" />
          </>
        )}
      </TabsContent>
    </Tabs>
  );
}

function Copy({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        });
      }}
    >
      {copied ? (
        <CheckIcon aria-hidden="true" data-icon="inline-start" />
      ) : (
        <CopyIcon aria-hidden="true" data-icon="inline-start" />
      )}
      {label}
    </Button>
  );
}

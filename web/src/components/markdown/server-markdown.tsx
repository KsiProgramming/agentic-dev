"use client";

import { ListIcon } from "lucide-react";
import { memo, useEffect, useId, useMemo, useState, type ReactNode } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { RenderBoundary } from "@/components/render-boundary";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import { CodeBlock, Diagram } from "./diagram";
import { hiddenAsText, knownHtml } from "./plugins";
import { formattable, sections, type Section } from "./sections";

/** Parts drawn at once, then this many more each time the page has had a breath. */
const AT_ONCE = 3;
/** A text longer than this with several headings gets a contents list. */
const LONG = 5_000;
const MAX_CONTENTS = 40;

const bare = <P extends { node?: unknown }>(props: P): Omit<P, "node"> => {
  const rest = { ...props };
  delete rest.node;
  return rest;
};

interface Hast {
  type: string;
  value?: string;
  tagName?: string;
  properties?: { className?: unknown };
  children?: Hast[];
}

function Pre({ node }: { node?: unknown }) {
  const code = (node as Hast | undefined)?.children?.find((c) => c.tagName === "code");
  const names = code?.properties?.className;
  const language = (Array.isArray(names) ? String(names[0] ?? "") : "").replace("language-", "");
  const text = (code?.children ?? [])
    .map((c) => c.value ?? "")
    .join("")
    .replace(/\n$/, "");
  return language === "mermaid" ? (
    <Diagram source={text} />
  ) : (
    <CodeBlock code={text} language={language} />
  );
}

/** What a server's Markdown adds to the console's elements. */
const EXTRA: Components = {
  pre: Pre,
  details: (props) => (
    <details
      {...bare(props)}
      className="rounded-md border border-border px-3 py-1.5 [&>*+*]:mt-2"
    />
  ),
  summary: (props) => (
    <summary
      {...bare(props)}
      className="min-h-6 cursor-pointer rounded-sm text-meta font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring"
    />
  ),
  table: (props) => (
    <div className="min-w-0 overflow-x-auto" tabIndex={0} role="group" aria-label="Table">
      <table
        {...bare(props)}
        className="border-collapse text-meta [&_td]:border [&_td]:border-border [&_td]:px-3 [&_td]:py-1.5 [&_td]:align-top [&_th]:border [&_th]:border-border [&_th]:bg-surface-subtle [&_th]:px-3 [&_th]:py-1.5 [&_th]:text-left"
      />
    </div>
  ),
};

/** Headings of a document: its levels are told apart by size and by a rule under the first. */
const HEADINGS: Components = {
  h1: (props) => (
    <h3 {...bare(props)} className="mt-2 border-b border-divider pb-1 text-page font-semibold" />
  ),
  h2: (props) => <h4 {...bare(props)} className="mt-2 text-section font-semibold" />,
  h3: (props) => <h5 {...bare(props)} className="mt-1 text-body font-semibold" />,
  h4: (props) => <h6 {...bare(props)} className="text-meta font-semibold" />,
};

const AS_WRITTEN = "break-words whitespace-pre-wrap";

const Part = memo(function Part({
  section,
  format,
  components,
}: {
  section: Section;
  format: boolean;
  components: Components;
}) {
  const asWritten = <p className={AS_WRITTEN}>{section.text}</p>;
  if (!format) {
    return (
      <>
        <p className="text-caption text-foreground-secondary">
          This part is too large to format. It is shown as written.
        </p>
        {asWritten}
      </>
    );
  }
  const source = section.borrowed ? `${section.text}\n\n${section.borrowed}` : section.text;
  return (
    <RenderBoundary fallback={asWritten}>
      <Markdown
        remarkPlugins={[
          remarkGfm,
          knownHtml,
          [hiddenAsText, { own: section.text.length, lent: section.lent }],
        ]}
        components={components}
        disallowedElements={["img"]}
        skipHtml
      >
        {source}
      </Markdown>
    </RenderBoundary>
  );
});

/**
 * Markdown from a server, part by part: each within its limits, the first ones at once and the
 * rest a few at a time, so the page keeps answering. `document` draws it as a document to read,
 * with a contents list when it is long.
 */
export function ServerMarkdown({
  text,
  className,
  partClassName,
  elements,
  document,
}: {
  text: string;
  className?: string;
  partClassName: string;
  elements: Components;
  document?: boolean;
}) {
  const id = useId();
  const parts = useMemo(() => sections(text), [text]);
  const format = useMemo(() => formattable(parts), [parts]);
  const [shown, setShown] = useState(AT_ONCE);
  const components = useMemo(
    () => ({ ...elements, ...EXTRA, ...(document ? HEADINGS : {}) }),
    [elements, document],
  );
  useEffect(() => {
    if (shown >= parts.length) return;
    const next = setTimeout(() => setShown((n) => n + AT_ONCE), 0);
    return () => clearTimeout(next);
  }, [shown, parts.length]);

  const entries = useMemo(() => {
    const titled = parts.flatMap((p, i) =>
      p.title ? [{ i, title: p.title, level: p.level! }] : [],
    );
    const depth = titled.length > MAX_CONTENTS ? 2 : 3;
    return titled.filter((entry) => entry.level <= depth);
  }, [parts]);
  const listed = document && text.length > LONG && entries.length >= 4;

  function go(i: number) {
    setShown(parts.length);
    setTimeout(() => {
      const part = window.document.getElementById(`${id}-${i}`);
      part?.scrollIntoView({ block: "start" });
      part?.focus({ preventScroll: true });
    }, 0);
  }

  const body = (
    <div className="flex min-w-0 flex-col gap-4">
      {parts.map((section, i) => (
        <div
          key={i}
          id={`${id}-${i}`}
          tabIndex={listed ? -1 : undefined}
          className={cn(
            partClassName,
            "scroll-mt-16 rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring",
            document && i > 0 && section.level === 1 && "border-t border-divider pt-4",
          )}
        >
          {i < shown ? (
            <Part section={section} format={format[i]!} components={components} />
          ) : (
            <p className={AS_WRITTEN}>{section.text}</p>
          )}
        </div>
      ))}
    </div>
  );

  return (
    <div data-testid="untrusted-markdown" className={cn("@container min-w-0", className)}>
      {listed ? (
        <div className="flex flex-col gap-4 @2xl:grid @2xl:grid-cols-[minmax(0,1fr)_13rem]">
          <Contents entries={entries} go={go} />
          {body}
        </div>
      ) : (
        body
      )}
    </div>
  );
}

function Contents({
  entries,
  go,
}: {
  entries: { i: number; title: string; level: number }[];
  go: (i: number) => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const top = Math.min(...entries.map((e) => e.level));
  const list: ReactNode = entries.map((entry) => (
    <li key={entry.i} style={{ paddingLeft: `${(entry.level - top) * 0.75}rem` }}>
      <button
        type="button"
        onClick={() => go(entry.i)}
        className="min-h-6 w-full rounded-sm px-1 py-0.5 text-left text-caption break-words text-foreground-secondary outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      >
        {entry.title}
      </button>
    </li>
  ));
  return (
    <nav
      aria-label="Contents"
      className="min-w-0 @2xl:sticky @2xl:top-16 @2xl:order-2 @2xl:max-h-[calc(100vh-6rem)] @2xl:self-start @2xl:overflow-auto"
    >
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="@2xl:hidden"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
      >
        <ListIcon aria-hidden="true" data-icon="inline-start" />
        Contents
      </Button>
      <p className="hidden px-1 pb-1 text-caption font-medium text-muted-foreground @2xl:block">
        Contents
      </p>
      <ul
        id={id}
        className={cn("flex flex-col gap-0.5 pt-2 @2xl:flex @2xl:pt-0", !open && "hidden")}
      >
        {list}
      </ul>
    </nav>
  );
}

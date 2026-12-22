"use client";

import { CheckIcon, CopyIcon } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

import { MAX_DIAGRAM, MAX_EDGES, refusal } from "./diagram-source";

/**
 * A diagram written in a server's Markdown (15.8). The library draws it with its strictest
 * settings, and the drawing is shown as an image: a browser runs no script in an image, follows
 * no link in it and loads nothing from it.
 */

interface Drawing {
  url: string;
  width: number;
  height: number;
}

/** The smallest a drawing is scaled to before its box scrolls instead. */
const MIN_SCALE = 0.7;

/** One at a time: drawing blocks the page, and the library keeps its settings in one place. */
let queue: Promise<unknown> = Promise.resolve();

async function draw(id: string, source: string, dark: boolean): Promise<Drawing> {
  const mermaid = (await import("mermaid")).default;
  // A breath between two diagrams, so the page answers in between.
  await new Promise((resolve) => setTimeout(resolve, 0));
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    suppressErrorRendering: true,
    htmlLabels: false,
    // Wide enough that a name is not broken in the middle of a word.
    flowchart: { htmlLabels: false, wrappingWidth: 400 },
    class: { htmlLabels: false },
    theme: dark ? "dark" : "neutral",
    fontFamily: "ui-sans-serif, system-ui, sans-serif",
    maxTextSize: MAX_DIAGRAM,
    maxEdges: MAX_EDGES,
  });
  const { svg } = await mermaid.render(id, source);
  return image(svg);
}

/** The drawing as an image of its own size. Parsed as HTML, which forgives what XML does not. */
export function image(svg: string): Drawing {
  const root = new DOMParser().parseFromString(svg, "text/html").querySelector("svg");
  const [, , width = 0, height = 0] = (root?.getAttribute("viewBox") ?? "")
    .split(/[\s,]+/)
    .map(Number);
  if (!root || !(width > 0) || !(height > 0)) throw new Error("no drawing");
  root.setAttribute("width", String(width));
  root.setAttribute("height", String(height));
  root.removeAttribute("style");
  const xml = new XMLSerializer().serializeToString(root);
  return { url: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(xml)}`, width, height };
}

/** Whether the element is on screen or close: a diagram far down is not drawn yet. */
function useNear() {
  const box = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (near || !box.current) return;
    const seen = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true);
      },
      { rootMargin: "600px" },
    );
    seen.observe(box.current);
    return () => seen.disconnect();
  }, [near]);
  return [box, near] as const;
}

function useDark() {
  const read = () => document.documentElement.classList.contains("dark");
  const [dark, setDark] = useState(read);
  useEffect(() => {
    const watch = new MutationObserver(() => setDark(read()));
    watch.observe(document.documentElement, { attributeFilter: ["class"] });
    return () => watch.disconnect();
  }, []);
  return dark;
}

export function CopyCode({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      aria-label={copied ? "Copied" : label}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        });
      }}
    >
      {copied ? <CheckIcon aria-hidden="true" /> : <CopyIcon aria-hidden="true" />}
    </Button>
  );
}

/** A block of code under a bar with its language and a Copy button. No syntax colours: colour
 * means status only. */
export function CodeBlock({
  code,
  language,
  children,
}: {
  code: string;
  language: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="min-w-0 overflow-hidden rounded-md border border-border bg-surface-subtle">
      <div className="flex items-center justify-between gap-2 border-b border-divider py-0.5 pr-1 pl-3">
        <span className="truncate font-mono text-caption text-muted-foreground">
          {language || "text"}
        </span>
        <div className="flex items-center gap-1">
          {children}
          <CopyCode text={code} label="Copy the code" />
        </div>
      </div>
      <pre
        tabIndex={0}
        className="max-h-[32rem] overflow-auto p-3 font-mono text-caption text-foreground"
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}

const KINDS: Record<string, string> = {
  graph: "Flowchart",
  flowchart: "Flowchart",
  sequenceDiagram: "Sequence diagram",
  classDiagram: "Class diagram",
  erDiagram: "Entity relationship diagram",
  stateDiagram: "State diagram",
  "stateDiagram-v2": "State diagram",
  gantt: "Gantt chart",
  gitGraph: "Git graph",
};

export function Diagram({ source }: { source: string }) {
  const id = `diagram-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const [box, near] = useNear();
  const dark = useDark();
  const [asSource, setAsSource] = useState(false);
  const refused = useMemo(() => refusal(source), [source]);
  const [result, setResult] = useState<{ drawing?: Drawing; failed?: true; dark: boolean }>();

  useEffect(() => {
    if (!near || refused !== null) return;
    let wanted = true;
    const next = queue.then(() => (wanted ? draw(id, source, dark) : undefined));
    queue = next.catch(() => {});
    next.then(
      (drawing) => {
        if (wanted && drawing) setResult({ drawing, dark });
      },
      () => {
        if (wanted) setResult({ failed: true, dark });
      },
    );
    return () => {
      wanted = false;
    };
  }, [near, refused, source, dark, id]);

  const kind = KINDS[source.trim().split(/\s/, 1)[0] ?? ""] ?? "Diagram";
  const why = refused ?? (result?.failed ? "it could not be read" : null);
  const drawing = why ? undefined : result?.drawing;

  return (
    <figure ref={box} className="flex min-w-0 flex-col gap-1">
      {drawing && !asSource ? (
        <div className="min-w-0 overflow-hidden rounded-md border border-border">
          <div className="flex items-center justify-between gap-2 border-b border-divider bg-surface-subtle py-0.5 pr-1 pl-3">
            <span className="truncate text-caption text-muted-foreground">{kind}</span>
            <div className="flex items-center gap-1">
              <Button type="button" variant="ghost" size="sm" onClick={() => setAsSource(true)}>
                Show source
              </Button>
              <CopyCode text={source} label="Copy the code" />
            </div>
          </div>
          <div
            tabIndex={0}
            role="group"
            aria-label={`${kind}, scrollable`}
            className="max-h-[32rem] overflow-auto p-3"
          >
            {/* eslint-disable-next-line @next/next/no-img-element -- a drawing made here */}
            <img
              src={drawing.url}
              width={drawing.width}
              height={drawing.height}
              alt={`${kind}. Its source is one button away.`}
              // Fitted to the box, and never so small that its text cannot be read.
              style={{ minWidth: drawing.width * MIN_SCALE, maxWidth: drawing.width }}
              className="mx-auto h-auto w-full"
            />
          </div>
        </div>
      ) : (
        <CodeBlock code={source} language="mermaid">
          {drawing ? (
            <Button type="button" variant="ghost" size="sm" onClick={() => setAsSource(false)}>
              Show diagram
            </Button>
          ) : null}
        </CodeBlock>
      )}
      {why ? (
        <figcaption className="text-caption text-foreground-secondary">
          Not drawn: {why}. This is its source.
        </figcaption>
      ) : null}
    </figure>
  );
}

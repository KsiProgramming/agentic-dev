"use client";

import { CheckIcon, CopyIcon, Maximize2Icon, ZoomInIcon, ZoomOutIcon } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import { Percent } from "@/components/display";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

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

/** Whether a box holds more than it shows. */
function useCut(drawing: Drawing | undefined) {
  const box = useRef<HTMLDivElement>(null);
  const [cut, setCut] = useState(false);
  const measure = useCallback(() => {
    const at = box.current;
    if (at) setCut(at.scrollWidth > at.clientWidth + 1 || at.scrollHeight > at.clientHeight + 1);
  }, []);
  useEffect(() => {
    measure();
    if (typeof ResizeObserver === "undefined" || !box.current) return;
    const watch = new ResizeObserver(measure);
    watch.observe(box.current);
    return () => watch.disconnect();
  }, [drawing, measure]);
  return { box, cut, measure };
}

const [MIN_ZOOM, MAX_ZOOM, STEP] = [0.1, 8, 1.25];

/** The drawing on the whole screen: fitted to it, or zoomed and moved by scrolling. The same image
 * as in the page, so nothing in it runs, links or loads here either. */
function Large({ drawing, kind }: { drawing: Drawing; kind: string }) {
  /** Null fits the screen. */
  const [zoom, setZoom] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const fitted = () => {
    const { clientWidth: width = 0, clientHeight: height = 0 } = box.current ?? {};
    return Math.min(width / drawing.width, height / drawing.height) || 1;
  };
  const by = (factor: number) =>
    setZoom((now) => {
      // Fitted, a drawing may be past either limit: a step never turns it the other way.
      const fit = fitted();
      const next = (now ?? fit) * factor;
      return Math.min(Math.max(MAX_ZOOM, fit), Math.max(Math.min(MIN_ZOOM, fit), next));
    });
  return (
    <Dialog onOpenChange={() => setZoom(null)}>
      <DialogTrigger asChild>
        <Button type="button" variant="ghost" size="sm">
          <Maximize2Icon aria-hidden="true" data-icon="inline-start" />
          Open large
        </Button>
      </DialogTrigger>
      <DialogContent
        className="flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] max-w-none flex-col gap-3 sm:max-w-none"
        onKeyDown={(event) => {
          if (event.ctrlKey || event.metaKey || event.altKey) return;
          if (event.key === "+" || event.key === "=") by(STEP);
          else if (event.key === "-") by(1 / STEP);
          else if (event.key === "0") setZoom(null);
          else return;
          event.preventDefault();
        }}
      >
        <DialogTitle className="pr-10 text-section font-semibold">{kind}</DialogTitle>
        <DialogDescription className="sr-only">
          Plus and minus zoom, 0 fits it to the screen. Scroll or use the arrow keys to move.
        </DialogDescription>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="icon-sm"
            aria-label="Zoom out"
            onClick={() => by(1 / STEP)}
          >
            <ZoomOutIcon aria-hidden="true" />
          </Button>
          <Button
            type="button"
            variant="outline"
            size="icon-sm"
            aria-label="Zoom in"
            onClick={() => by(STEP)}
          >
            <ZoomInIcon aria-hidden="true" />
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => setZoom(null)}>
            Fit to screen
          </Button>
          <span role="status" className="text-caption text-foreground-secondary">
            {zoom === null ? "Fitted" : <Percent value={zoom} />}
          </span>
        </div>
        <div
          ref={box}
          tabIndex={0}
          role="group"
          aria-label={`${kind}, large, scrollable`}
          className="min-h-0 flex-1 overflow-auto rounded-md border border-border"
        >
          {/* eslint-disable-next-line @next/next/no-img-element -- a drawing made here */}
          <img
            src={drawing.url}
            alt={`${kind}, large.`}
            style={zoom === null ? undefined : { width: drawing.width * zoom }}
            className={zoom === null ? "size-full object-contain" : "mx-auto h-auto max-w-none"}
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}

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
  const { box: inline, cut, measure } = useCut(asSource ? undefined : drawing);

  return (
    <figure ref={box} className="flex min-w-0 flex-col gap-1">
      {drawing && !asSource ? (
        <div className="min-w-0 overflow-hidden rounded-md border border-border">
          <div className="flex flex-wrap items-center justify-between gap-x-2 border-b border-divider bg-surface-subtle py-0.5 pr-1 pl-3">
            <span className="truncate text-caption text-muted-foreground">{kind}</span>
            <div className="ml-auto flex items-center gap-1">
              <Large drawing={drawing} kind={kind} />
              <Button type="button" variant="ghost" size="sm" onClick={() => setAsSource(true)}>
                Show source
              </Button>
              <CopyCode text={source} label="Copy the code" />
            </div>
          </div>
          <div
            ref={inline}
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
              onLoad={measure}
              // Fitted to the box, and never so small that its text cannot be read.
              style={{ minWidth: drawing.width * MIN_SCALE, maxWidth: drawing.width }}
              className="mx-auto h-auto w-full"
            />
          </div>
          {cut ? (
            <p className="border-t border-divider bg-surface-subtle px-3 py-1 text-caption text-foreground-secondary">
              Part of the diagram is out of view: scroll, or open it large.
            </p>
          ) : null}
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

import type { ReactNode } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { RenderBoundary } from "@/components/render-boundary";
import { cn } from "@/lib/utils";

/** The props react-markdown passes, without its `node` (not a DOM attribute). */
export function plain<P extends { node?: unknown }>(props: P): Omit<P, "node"> {
  const rest = { ...props };
  delete rest.node;
  return rest;
}

export const LINK_CLASS = "text-foreground underline underline-offset-4";

/** Markdown elements in the console's quiet style; links are each caller's own. */
export const MARKDOWN_ELEMENTS: Components = {
  h1: (props) => <h3 {...plain(props)} className="text-section font-semibold" />,
  h2: (props) => <h4 {...plain(props)} className="text-section font-semibold" />,
  h3: (props) => <h5 {...plain(props)} className="font-semibold" />,
  h4: (props) => <h6 {...plain(props)} className="font-semibold" />,
  ul: (props) => <ul {...plain(props)} className="list-disc pl-5" />,
  ol: (props) => <ol {...plain(props)} className="list-decimal pl-5" />,
  code: (props) => (
    <code {...plain(props)} className="rounded-sm bg-muted px-1 py-0.5 font-mono text-[0.85em]" />
  ),
  pre: (props) => (
    <pre
      {...plain(props)}
      className="overflow-x-auto rounded-md border bg-surface-subtle p-3 font-mono text-caption [&_code]:bg-transparent [&_code]:p-0"
    />
  ),
  blockquote: (props) => (
    <blockquote {...plain(props)} className="border-l-2 pl-3 text-muted-foreground" />
  ),
  table: (props) => (
    <div className="overflow-x-auto">
      <table
        {...plain(props)}
        className="text-meta [&_td]:border [&_td]:px-2 [&_th]:border [&_th]:px-2"
      />
    </div>
  ),
};

/** The layout both kinds of Markdown share: reading text stops at 72 characters, code blocks and
 * tables use the whole width. */
export const MARKDOWN_CLASS =
  "flex min-w-0 flex-col gap-2 text-body break-words *:max-w-prose [&_p]:whitespace-pre-wrap [&>div]:max-w-none [&>pre]:max-w-none";

/** Only a full web or mail address is a link: a query string or a path would move about this
 * app on the say-so of someone else's text. */
const EXTERNAL = /^(https?:\/\/|mailto:)/i;

const UNTRUSTED: Components = {
  ...MARKDOWN_ELEMENTS,
  a: (props) => {
    const { href, children, ...rest } = plain(props);
    if (!href || !EXTERNAL.test(href)) return <span>{children as ReactNode}</span>;
    return (
      <a {...rest} href={href} target="_blank" rel="noreferrer" className={LINK_CLASS}>
        {children}
      </a>
    );
  },
};

interface MdNode {
  type: string;
  value?: string;
  identifier?: string;
  position?: { start: { offset?: number }; end: { offset?: number } };
  children?: MdNode[];
}

/** What Markdown would leave out of the page: raw HTML, an image and its words, and a link or
 * footnote definition nothing points to (`[//]: # (...)`, `[INFO]: done`). */
function hiddenAsText() {
  return (tree: MdNode, file: { value: unknown }) => {
    const source = String(file.value);
    const used = new Set<string>();
    const collect = (node: MdNode) => {
      if (node.type === "linkReference" || node.type === "footnoteReference") {
        used.add(`${node.type === "linkReference" ? "link" : "note"}:${node.identifier}`);
      }
      node.children?.forEach(collect);
    };
    collect(tree);

    const written = (node: MdNode) =>
      source.slice(node.position?.start.offset ?? 0, node.position?.end.offset ?? 0);
    const unused = (node: MdNode) =>
      (node.type === "definition" && !used.has(`link:${node.identifier}`)) ||
      (node.type === "footnoteDefinition" && !used.has(`note:${node.identifier}`));

    const walk = (node: MdNode) => {
      node.children = node.children?.map((child) => {
        const hidden = ["html", "image", "imageReference"].includes(child.type);
        if (!hidden && !unused(child)) {
          walk(child);
          return child;
        }
        const text: MdNode = {
          type: "text",
          value: child.type === "html" ? child.value : written(child),
        };
        // Between blocks, text needs a paragraph of its own.
        return ["root", "blockquote", "listItem", "footnoteDefinition"].includes(node.type)
          ? { type: "paragraph", children: [text] }
          : text;
      });
    };
    walk(tree);
  };
}

/** Past these, another system's text is shown as written: parsing it can take half a minute. */
const MAX_LENGTH = 100_000;
const MAX_MARKS = 5_000;

const tooHeavy = (text: string) =>
  text.length > MAX_LENGTH || (text.match(/[*_[]/g)?.length ?? 0) > MAX_MARKS;

/** Markdown from another system (an MCP server's resource or prompt). Raw HTML and images are
 * never rendered: the text is data, not a page. HTML is dropped, or with `htmlAsText` everything
 * Markdown would leave out is shown as the text it is. */
export function UntrustedMarkdown({
  text,
  className,
  htmlAsText,
}: {
  text: string;
  className?: string;
  htmlAsText?: boolean;
}) {
  const asWritten = <p className="break-words whitespace-pre-wrap">{text}</p>;
  return (
    <div data-testid="untrusted-markdown" className={cn(MARKDOWN_CLASS, className)}>
      {tooHeavy(text) ? (
        asWritten
      ) : (
        <RenderBoundary key={text} fallback={asWritten}>
          <Markdown
            remarkPlugins={htmlAsText ? [remarkGfm, hiddenAsText] : [remarkGfm]}
            components={UNTRUSTED}
            disallowedElements={["img"]}
            skipHtml
          >
            {text}
          </Markdown>
        </RenderBoundary>
      )}
    </div>
  );
}

/** `code`, and **bold** that stands apart: `2**8` and `src/**` are not bold. */
const MARKS = /(`[^`\n]+`|(?<![\w/*])\*\*[^\s*](?:[^*\n]*[^\s*])?\*\*(?![\w/*]))/;

/** A line of another system's help text with its `code` and **bold** drawn, for places too small
 * for blocks (a field's help, a row's preview). Everything else is the text it is. */
export function InlineMarkup({ text }: { text: string }) {
  return text.split(MARKS).map((part, i) => {
    if (i % 2 === 0) return part;
    return part.startsWith("`") ? (
      <code key={i} className="rounded-sm bg-muted px-1 font-mono text-[0.85em] break-all">
        {part.slice(1, -1)}
      </code>
    ) : (
      <strong key={i} className="font-semibold">
        {part.slice(2, -2)}
      </strong>
    );
  });
}

/** The text without the marks that start a heading or a list item, for a two-line preview. */
export function previewOf(markdown: string): string {
  return markdown.replace(/^[ \t]*(#{1,6}|[-*])[ \t]+/gm, "");
}

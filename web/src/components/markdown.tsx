import type { ReactNode } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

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
  children?: MdNode[];
}

/** Turns each piece of raw HTML into the text it is, so nothing is lost and nothing is rendered. */
function htmlToText() {
  const walk = (node: MdNode) => {
    node.children = node.children?.map((child) => {
      if (child.type !== "html") {
        walk(child);
        return child;
      }
      const text: MdNode = { type: "text", value: child.value };
      // Between blocks, text needs a paragraph of its own.
      return ["root", "blockquote", "listItem"].includes(node.type)
        ? { type: "paragraph", children: [text] }
        : text;
    });
  };
  return walk;
}

/** Markdown from another system (an MCP server's resource or prompt). Raw HTML and images are
 * never rendered: the text is data, not a page. HTML is dropped, or with `htmlAsText` shown as
 * the text it is. */
export function UntrustedMarkdown({
  text,
  className,
  htmlAsText,
}: {
  text: string;
  className?: string;
  htmlAsText?: boolean;
}) {
  return (
    <div data-testid="untrusted-markdown" className={cn(MARKDOWN_CLASS, className)}>
      <Markdown
        remarkPlugins={htmlAsText ? [remarkGfm, htmlToText] : [remarkGfm]}
        components={UNTRUSTED}
        disallowedElements={["img"]}
        skipHtml
      >
        {text}
      </Markdown>
    </div>
  );
}

/** A line of another system's help text with its `code` and **bold** drawn, for places too small
 * for blocks (a field's help, a row's preview). Everything else is the text it is. */
export function InlineMarkup({ text }: { text: string }) {
  return text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).map((part, i) => {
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

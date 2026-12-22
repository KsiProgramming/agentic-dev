import Link from "next/link";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import {
  LINK_CLASS,
  MARKDOWN_CLASS,
  MARKDOWN_ELEMENTS,
  plain,
} from "@/components/markdown";
import { cn } from "@/lib/utils";

/** Links open in a new tab, except a link that is only a query string (`?step=…&turn=…`, the
 * answers of 14.4): it moves within the console. */
const COMPONENTS: Components = {
  ...MARKDOWN_ELEMENTS,
  a: (props) => {
    const { href, ...rest } = plain(props);
    if (href?.startsWith("?")) {
      return <Link {...rest} href={href} className={LINK_CLASS} />;
    }
    return <a {...rest} href={href} target="_blank" rel="noreferrer" className={LINK_CLASS} />;
  },
};

/**
 * One agent turn's text as Markdown. Raw HTML in it (e.g. `<!-- module: src -->` markers) is
 * dropped, never rendered, and so are images (an image URL would make the browser fetch it): the
 * text is data, not a page.
 */
export function AgentMessage({
  text,
  streaming = false,
  className,
}: {
  text: string;
  streaming?: boolean;
  className?: string;
}) {
  return (
    <div
      data-testid="agent-message"
      data-streaming={streaming || undefined}
      className={cn(MARKDOWN_CLASS, className)}
    >
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={COMPONENTS}
        disallowedElements={["img"]}
        skipHtml
      >
        {text}
      </Markdown>
      {streaming ? (
        <span
          aria-hidden="true"
          className="-mt-2 inline-block h-4 w-1.5 bg-muted-foreground/60 motion-safe:animate-pulse"
        />
      ) : null}
    </div>
  );
}

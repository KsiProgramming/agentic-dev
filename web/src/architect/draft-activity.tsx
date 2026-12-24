"use client";

import {
  ChevronRightIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  CoinsIcon,
  MessageSquareIcon,
  RotateCwIcon,
  WrenchIcon,
  type LucideIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import { JsonView } from "@/components/json-view";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { TokenCount } from "@/components/display";
import { AgentMessage } from "@/runs/console/agent-message";

import type { DraftEvent } from "./api";

/** The architect's tool names, as the model sees them (`architect__propose_ops`) or as the
 * platform names them (`architect.propose_ops`). */
export function toolLabel(name: string): string {
  return name.replace("__", ".");
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function Row({
  icon: Icon,
  summary,
  children,
  tone,
}: {
  icon: LucideIcon;
  summary: ReactNode;
  children?: ReactNode;
  tone?: "error";
}) {
  const [open, setOpen] = useState(false);
  const head = (
    <span className="flex min-w-0 flex-1 items-center gap-2">
      <Icon
        aria-hidden="true"
        className={
          tone === "error"
            ? "size-4 shrink-0 text-status-failed"
            : "size-4 shrink-0 text-muted-foreground"
        }
      />
      <span className="min-w-0 truncate text-meta text-foreground-secondary">{summary}</span>
    </span>
  );
  if (!children) return <div className="flex items-center py-2">{head}</div>;
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="py-1">
      <CollapsibleTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-auto w-full justify-start gap-2 px-0 py-1 font-normal hover:bg-transparent"
        >
          {head}
          <ChevronRightIcon
            aria-hidden="true"
            className="size-4 shrink-0 text-muted-foreground transition-transform data-[open=true]:rotate-90"
            data-open={open}
          />
        </Button>
      </CollapsibleTrigger>
      <CollapsibleContent className="pb-2 pl-6">{children}</CollapsibleContent>
    </Collapsible>
  );
}

/** One event of the agent, in one line, with what it carried one click away. Every value here is
 * repo content or a model's words: it is shown as text. */
function Event({ event, agent }: { event: Pick<DraftEvent, "type" | "payload">; agent: string }) {
  const p = event.payload;
  switch (event.type) {
    case "tool_call":
      return (
        <Row
          icon={WrenchIcon}
          summary={
            <>
              Called <span className="font-mono">{toolLabel(text(p.name))}</span>
            </>
          }
        >
          <JsonView value={p.arguments ?? {}} label="Arguments" openDepth={1} />
        </Row>
      );
    case "tool_result":
      return (
        <Row
          icon={p.is_error === true ? CircleAlertIcon : CircleCheckIcon}
          tone={p.is_error === true ? "error" : undefined}
          summary={p.is_error === true ? "The tool refused" : "The tool answered"}
        >
          <pre className="max-h-96 overflow-auto rounded-md border bg-surface-subtle p-3 font-mono text-caption break-all whitespace-pre-wrap">
            {text(p.output)}
          </pre>
        </Row>
      );
    case "message":
      return (
        <Row icon={MessageSquareIcon} summary={`${agent} said`}>
          <AgentMessage text={text(p.text)} />
        </Row>
      );
    case "usage":
      return (
        <Row
          icon={CoinsIcon}
          summary={
            <>
              Used <TokenCount value={Number(p.input_tokens ?? 0)} label="in" focusable={false} />{" "}
              and <TokenCount value={Number(p.output_tokens ?? 0)} label="out" focusable={false} />
              {p.model ? (
                <>
                  {" "}
                  on <span className="font-mono">{text(p.model)}</span>
                </>
              ) : null}
            </>
          }
        />
      );
    case "attempt":
      return (
        <Row
          icon={RotateCwIcon}
          summary={`Started again after the worker stopped (attempt ${Number(p.attempt ?? 2)})`}
        />
      );
    case "failed":
      return (
        <Row icon={CircleAlertIcon} tone="error" summary="The provider reported a failure">
          <p className="text-meta break-words whitespace-pre-wrap">{text(p.error)}</p>
        </Row>
      );
    case "cancelled":
      return <Row icon={CircleAlertIcon} summary="Cancelled" />;
    case "completed":
      return <Row icon={CircleCheckIcon} summary={`${agent} finished`} />;
    default:
      return <Row icon={MessageSquareIcon} summary={event.type} />;
  }
}

/** The draft's Activity: what the Architect did, in order (tool calls and their answers, its
 * messages, its usage), so a person can read how the draft came about. */
export function DraftActivity({
  events,
  agent = "The Architect",
}: {
  /** The events of a draft of the Architect, or of one made from a file (15.5): same shape. */
  events: Pick<DraftEvent, "seq" | "type" | "payload">[];
  agent?: string;
}) {
  return (
    <ol aria-label="Activity" className="flex flex-col divide-y divide-divider">
      {events.map((event) => (
        <li key={event.seq} data-testid="draft-event" data-type={event.type}>
          <Event event={event} agent={agent} />
        </li>
      ))}
    </ol>
  );
}

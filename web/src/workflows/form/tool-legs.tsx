"use client";

import type { Registry } from "@rjsf/utils";

import { ValueTooltip } from "@/components/display/value-tooltip";
import { Badge } from "@/components/ui/badge";

import type { ToolManifest } from "../node-types";

/**
 * The legs of the lethal trifecta a tool holds (13.9), shown beside its name in the side panel.
 * Neutral outline badges, never coloured (colour means status only); the manifest says which, so
 * the app keeps no list of tools. An outward tool whose route does not count says why in a tooltip.
 */

/** What the side panel hands its form beside the builder's context: the tools its node may be
 * granted. */
export interface ToolsFormContext {
  tools?: ToolManifest[];
}

/** The manifest of tool `name` among those the form was given, when it holds a leg: a tool with
 * none has nothing to show or describe. */
export function toolFromRegistry(registry: Registry, name: unknown): ToolManifest | undefined {
  const context = registry.formContext as ToolsFormContext | undefined;
  const tool = typeof name === "string" ? context?.tools?.find((t) => t.name === name) : undefined;
  return tool && legLabels(tool).length > 0 ? tool : undefined;
}

/** The leg labels of `tool`, in a fixed order. */
export function legLabels(tool: ToolManifest): string[] {
  return [
    ...(tool.reads_private ? ["Private data"] : []),
    ...(tool.reads_untrusted ? ["Untrusted input"] : []),
    ...(tool.sends_out ? ["Sends out"] : []),
  ];
}

/** The text a screen reader gets for `tool`'s legs. */
export function legsDescription(tool: ToolManifest): string {
  const labels = legLabels(tool);
  const exempt = tool.exempt ? `Exempt: ${tool.exempt}.` : "";
  return [labels.length ? `${labels.join(", ")}.` : "", exempt].filter(Boolean).join(" ");
}

/** The badges of `tool`'s legs; nothing for a tool that holds none. They take no tab stop. */
export function ToolLegs({ tool, id }: { tool: ToolManifest; id: string }) {
  const labels = legLabels(tool);
  if (labels.length === 0) return null;
  return (
    <span id={id} className="flex flex-wrap items-center gap-1">
      <span className="sr-only">{legsDescription(tool)}</span>
      {labels.map((label) => (
        <Badge
          key={label}
          variant="outline"
          aria-hidden="true"
          className="h-5 text-muted-foreground"
        >
          {label}
        </Badge>
      ))}
      {tool.exempt ? (
        <ValueTooltip content={tool.exempt}>
          <Badge variant="outline" aria-hidden="true" className="h-5 text-muted-foreground">
            Exempt
          </Badge>
        </ValueTooltip>
      ) : null}
    </span>
  );
}

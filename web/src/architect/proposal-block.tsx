"use client";

import { useId } from "react";

import { Checkbox } from "@/components/ui/checkbox";

import type { Change } from "./changes";

/**
 * The pieces of a proposal's changes, shared by the Architect's chat (9.5) and the adaptation card
 * (9.8): a change as a line with its rationale, and as a row to tick (with what ticking it also
 * adds). Everything the Architect wrote is shown as text.
 */

export const KIND_LABEL: Record<Change["kind"], string> = {
  add: "Add",
  change: "Change",
  remove: "Remove",
  move: "Move",
  wrap: "Wrap in",
};

export function ChangeList({
  changes,
  marks,
}: {
  changes: Change[];
  marks?: Map<string, boolean>;
}) {
  return (
    <ul className="flex flex-col gap-1" aria-label="Changes">
      {changes.map((change) => (
        <li key={change.id} className="flex flex-col text-meta">
          <span>
            {marks ? (marks.get(change.id) ? "Accepted · " : "Refused · ") : null}
            {KIND_LABEL[change.kind]} <span className="font-mono">{change.nodeId}</span>
          </span>
          {change.rationale ? (
            <span className="text-caption text-foreground-secondary">{change.rationale}</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function ChangeRow({
  change,
  extra,
  checked,
  disabled,
  onTick,
  onHighlight,
}: {
  change: Change;
  extra: Change[];
  checked: boolean;
  disabled: boolean;
  onTick: (on: boolean) => void;
  onHighlight?: (nodeId: string | null) => void;
}) {
  const id = useId();
  return (
    <li
      className="flex items-start gap-2"
      onMouseEnter={() => onHighlight?.(change.nodeId)}
      onMouseLeave={() => onHighlight?.(null)}
      onFocus={() => onHighlight?.(change.nodeId)}
      onBlur={() => onHighlight?.(null)}
    >
      <Checkbox
        id={id}
        checked={checked}
        disabled={disabled}
        aria-describedby={extra.length > 0 ? `${id}-also` : undefined}
        onCheckedChange={(value) => onTick(value === true)}
        className="mt-0.5"
      />
      <div className="flex min-w-0 flex-col">
        <label htmlFor={id} className="text-meta">
          {KIND_LABEL[change.kind]} <span className="font-mono">{change.nodeId}</span>
        </label>
        {change.rationale ? (
          <span className="text-caption text-foreground-secondary">{change.rationale}</span>
        ) : null}
        {extra.length > 0 ? (
          <span id={`${id}-also`} className="text-caption text-foreground-secondary">
            Also adds <span className="font-mono">{extra.map((c) => c.nodeId).join(", ")}</span>
          </span>
        ) : null}
      </div>
    </li>
  );
}

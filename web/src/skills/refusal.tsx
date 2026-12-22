"use client";

import { CircleAlertIcon } from "lucide-react";

import { ApiError, detailOf, failure } from "@/api/errors";

/** Where each refusal of the server belongs: the sheet's `SKILL.md`, its files or its tools. */
export type Part = "skill_md" | "files" | "tools" | "form";
const PART_OF: Record<string, Part> = {
  skill_md_invalid: "skill_md",
  skill_name_invalid: "skill_md",
  skill_description_missing: "skill_md",
  skill_name_mismatch: "skill_md",
  skill_exists: "skill_md",
  skill_path_invalid: "files",
  skill_file_not_text: "files",
  skill_too_large: "form",
  unknown_tool: "tools",
};

export interface Refusal {
  part: Part;
  message: string;
  /** With `skill_exists`: the skill to add the import to. */
  existing: string | null;
}

export function refusalOf(error: unknown): Refusal {
  if (error instanceof ApiError && error.code) {
    const detail = detailOf(error.body) as { skill_id?: unknown } | null;
    const existing = typeof detail?.skill_id === "string" ? detail.skill_id : null;
    return { part: PART_OF[error.code] ?? "form", message: error.message, existing };
  }
  return { part: "form", message: failure(error), existing: null };
}

export function PartError({ refusal, part }: { refusal: Refusal | null; part: Part }) {
  if (refusal?.part !== part) return null;
  return (
    <p
      role="alert"
      data-part={part}
      className="flex items-start gap-1 text-meta text-status-failed"
    >
      <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
      <span className="min-w-0 break-words">{refusal.message}</span>
    </p>
  );
}

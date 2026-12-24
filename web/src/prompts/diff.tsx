"use client";

import { useState } from "react";

import { LG_UP, useMediaQuery } from "@/lib/use-media-query";
import { ChangeList, DiffBox } from "@/skills/compare-view";

import type { PromptArgument } from "./api";
import { argumentLines } from "./text";

/** What a version of a prompt holds, as far as a person compares it. */
export interface PromptContent {
  description: string;
  text: string;
  arguments: readonly Pick<PromptArgument, "name" | "description" | "required">[];
}

export function promptChanges(before: PromptContent, after: PromptContent) {
  return [
    {
      key: "description",
      label: "Description",
      path: "description.txt",
      original: before.description,
      modified: after.description,
    },
    {
      key: "text",
      label: "Instructions",
      path: "prompt.md",
      original: before.text,
      modified: after.text,
    },
    {
      key: "arguments",
      label: "Arguments",
      path: "arguments.txt",
      original: argumentLines(before.arguments),
      modified: argumentLines(after.arguments),
    },
  ]
    .filter((part) => part.original !== part.modified)
    .map((part) => ({ ...part, change: "changed" as const }));
}

/** The parts that differ, one at a time in the read-only diff view. */
export function PromptDiff({
  before,
  after,
  beforeName,
  afterName,
}: {
  before: PromptContent;
  after: PromptContent;
  beforeName: string;
  afterName: string;
}) {
  const sideBySide = useMediaQuery(LG_UP);
  const [chosen, setChosen] = useState<string | null>(null);
  const parts = promptChanges(before, after);
  const current = parts.find((p) => p.key === chosen) ?? parts[0];
  if (!current) {
    return <p className="text-meta text-foreground-secondary">No differences.</p>;
  }
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <ChangeList parts={parts} current={current.key} onChoose={setChosen} />
      <DiffBox
        key={`${current.key}-${sideBySide}`}
        testId="prompt-diff"
        path={current.path}
        original={current.original}
        modified={current.modified}
        sideBySide={sideBySide}
        labels={{
          original: `${current.label} in ${beforeName}`,
          modified: `${current.label} in ${afterName}`,
        }}
      />
    </div>
  );
}

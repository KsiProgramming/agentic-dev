import { FileTextIcon } from "lucide-react";

import { TruncatedPath } from "@/components/display";

import type { RuleFileLoaded, RuleFileUse, Step } from "../timeline";

/**
 * What an agent was told as conventions when its step started (15.1): the repo's root rule files
 * (`Repo rules: AGENTS.md`) and the workspace's rules. Nothing renders for a step that was told
 * neither. Paths are names from the repo, shown as text.
 */
export function RulesNote({ step }: { step: Pick<Step, "ruleFiles" | "workspaceRules"> }) {
  if (step.ruleFiles.length === 0 && !step.workspaceRules) return null;
  return (
    <p
      data-testid="rules-note"
      className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-meta text-muted-foreground"
    >
      {step.ruleFiles.length > 0 ? (
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="shrink-0">Repo rules</span>
          {step.ruleFiles.map((file) => (
            <RuleFileName key={file.path} file={file} />
          ))}
        </span>
      ) : null}
      {step.workspaceRules ? <span>Workspace rules</span> : null}
    </p>
  );
}

function RuleFileName({ file }: { file: RuleFileUse }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <TruncatedPath path={file.path} className="text-foreground-secondary" />
      {file.cut ? <span className="shrink-0">cut</span> : null}
    </span>
  );
}

/** A folder rule file that came with a tool result, under the call's line: its path, and "cut"
 * or "not loaded" when that applies. */
export function RuleFileLine({ file }: { file: RuleFileLoaded }) {
  return (
    <p
      data-testid="rule-file-loaded"
      className="mt-0.5 mb-1 ml-1.5 flex min-w-0 items-center gap-1.5 px-1.5 text-meta text-muted-foreground"
    >
      <FileTextIcon aria-hidden="true" className="size-3.5 shrink-0" />
      <span className="shrink-0">Repo rules</span>
      <TruncatedPath path={file.path} className="text-foreground-secondary" />
      {file.notLoaded ? (
        <span className="shrink-0">not loaded</span>
      ) : file.cut ? (
        <span className="shrink-0">cut</span>
      ) : null}
    </p>
  );
}

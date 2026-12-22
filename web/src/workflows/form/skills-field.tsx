"use client";

import { errorId, type FieldProps } from "@rjsf/utils";
import { CircleAlertIcon, TriangleAlertIcon } from "lucide-react";
import Link from "next/link";
import { useId, type ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { usePinnedSkillVersions, useSkills, type SkillSummary } from "@/skills/api";
import { MAX_SKILLS_PER_NODE } from "@/skills/limits";

import type { BuilderFormContext } from "./workflow-ref-field";

/** What the form around the `skills` field knows about the step (15.6). `grant` adds tools to the
 * step's `tools` as one edit; without it (a read-only panel) nothing is offered. */
export interface SkillPickerContext {
  workspaceId: string;
  nodeTools: readonly string[];
  grant?: (tools: string[]) => void;
  baseUrl?: string;
}

interface SkillRef {
  id: string;
  version: number;
}

const isRef = (value: unknown): value is SkillRef =>
  typeof value === "object" &&
  value !== null &&
  typeof (value as SkillRef).id === "string" &&
  typeof (value as SkillRef).version === "number";

const toolsText = (tools: readonly string[]) =>
  tools.length === 0 ? "Needs no tools" : `Needs ${tools.join(", ")}`;

function Row({
  name,
  version,
  checked,
  disabled,
  onToggle,
  description,
  tools,
  children,
}: {
  name: string;
  version: number;
  checked: boolean;
  disabled: boolean;
  onToggle: (checked: boolean) => void;
  description?: string;
  tools?: readonly string[];
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <li className="flex min-w-0 flex-col gap-1.5 rounded-lg border p-3" data-skill={name}>
      <div className="flex min-w-0 items-start gap-2">
        <Checkbox
          id={id}
          checked={checked}
          disabled={disabled}
          aria-describedby={`${id}-about`}
          onCheckedChange={(next) => onToggle(next === true)}
          className="mt-0.5"
        />
        <div id={`${id}-about`} className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex min-w-0 flex-wrap items-baseline gap-x-2">
            <Label htmlFor={id} className="min-w-0 font-mono break-all">
              {name}
            </Label>
            <span className="text-caption text-foreground-secondary tabular-nums">v{version}</span>
          </span>
          {description ? (
            <span className="text-meta break-words text-foreground-secondary">{description}</span>
          ) : null}
          {tools ? (
            <span className="text-caption break-words text-muted-foreground">
              {toolsText(tools)}
            </span>
          ) : null}
        </div>
      </div>
      {children}
    </li>
  );
}

/**
 * An agent's `skills` (15.6, `ui:field: skills`): the workspace's published skills at their
 * latest published version, and whatever the step has attached already, which stays listed and
 * removable even when it is a draft, unknown or the list did not load. Attaching pins a version
 * and never grants a tool; "Grant N tools" is a separate, explicit edit.
 */
export function SkillsField(props: FieldProps) {
  const { formData, onChange, fieldPathId, schema, name, disabled, readonly, rawErrors, registry } =
    props;
  const context = registry.formContext as
    (Partial<BuilderFormContext> & { skillPicker?: SkillPickerContext }) | undefined;
  const picker = context?.skillPicker;
  const workspaceId = picker?.workspaceId ?? context?.workspaceId ?? "";
  const baseUrl = picker?.baseUrl;
  const skills = useSkills(workspaceId, baseUrl, workspaceId !== "");
  const attached: SkillRef[] = Array.isArray(formData) ? formData.filter(isRef) : [];
  const locked = !!disabled || !!readonly;
  const nodeTools = picker?.nodeTools ?? [];

  const byId = new Map<string, SkillSummary>((skills.data ?? []).map((s) => [s.skill_id, s]));
  // A pin that is not the latest published version reads that version's own tools.
  const others = attached.filter((ref) => {
    const found = byId.get(ref.id);
    return found !== undefined && found.published?.version !== ref.version;
  });
  const versions = usePinnedSkillVersions(workspaceId, others, baseUrl);
  const versionOf = (ref: SkillRef) =>
    versions[others.findIndex((o) => o.id === ref.id && o.version === ref.version)];

  const set = (next: SkillRef[]) => onChange(next as never, fieldPathId.path);
  const full = attached.length >= MAX_SKILLS_PER_NODE;
  const offered = (skills.data ?? []).filter(
    (s) => s.published !== null && !attached.some((a) => a.id === s.skill_id),
  );
  const label = schema.title ?? name;

  function attachedRow(ref: SkillRef) {
    const found = byId.get(ref.id);
    const published = found?.published ?? null;
    const isPublishedOne = published?.version === ref.version;
    const pinned = !isPublishedOne && found ? versionOf(ref) : undefined;
    const shown = isPublishedOne ? published : pinned?.data;
    const missing = shown ? shown.tools.filter((t) => !nodeTools.includes(t)) : [];
    const notes: ReactNode[] = [];
    // A draft of a never published skill is allowed: said, not marked as wrong.
    let aside: string | null = null;
    if (skills.data !== undefined && !found) {
      notes.push("The workspace has no skill with this id. Remove it.");
    } else if (pinned?.isError) {
      notes.push(`Version ${ref.version} could not be loaded: ${pinned.error.message}`);
    } else if (pinned?.data && pinned.data.published_at === null) {
      if (published) {
        notes.push(
          `v${ref.version} is a draft. A skill with a published version cannot use its drafts.`,
        );
      } else {
        aside = `v${ref.version} is a draft. The skill has never been published.`;
      }
    }
    return (
      <Row
        key={ref.id}
        name={ref.id}
        version={ref.version}
        checked
        disabled={locked}
        onToggle={() => set(attached.filter((a) => a !== ref))}
        description={shown?.description}
        tools={shown?.tools}
      >
        {aside ? <p className="text-caption text-foreground-secondary">{aside}</p> : null}
        {notes.map((note, i) => (
          <p key={i} className="flex items-start gap-1 text-caption text-status-failed">
            <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            <span className="min-w-0 break-words">{note}</span>
          </p>
        ))}
        {missing.length > 0 ? (
          <Alert variant="waiting" role="status">
            <TriangleAlertIcon aria-hidden="true" />
            <AlertDescription className="flex flex-col items-start gap-2">
              <span className="break-words">
                This step does not grant <span className="font-mono">{missing.join(", ")}</span>,
                which the skill needs.
              </span>
              {picker?.grant && !locked ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => picker.grant?.(missing)}
                >
                  {missing.length === 1 ? "Grant 1 tool" : `Grant ${missing.length} tools`}
                </Button>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}
        {published && published.version > ref.version && !locked ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-caption text-foreground-secondary tabular-nums">
              {`v${ref.version} pinned · v${published.version} available`}
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() =>
                set(attached.map((a) => (a === ref ? { ...a, version: published.version } : a)))
              }
            >
              {`Use v${published.version}`}
            </Button>
          </div>
        ) : null}
      </Row>
    );
  }

  return (
    <fieldset id={fieldPathId.$id} className="flex min-w-0 flex-col gap-2">
      <legend className="text-meta font-medium text-foreground">{label}</legend>
      <p className="text-caption text-muted-foreground">
        The agent loads one when its task matches. Attaching grants no tool.{" "}
        <Link href="/skills" className="underline underline-offset-2">
          Manage skills
        </Link>
      </p>
      {workspaceId !== "" && skills.isPending ? (
        <p className="text-meta text-muted-foreground">Loading skills…</p>
      ) : null}
      {skills.isError ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription className="flex flex-col items-start gap-2">
            <span>{skills.error.message}</span>
            <Button type="button" size="sm" variant="outline" onClick={() => void skills.refetch()}>
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {attached.length + offered.length > 0 ? (
        <ul aria-label="Skills" className="flex min-w-0 flex-col gap-2">
          {attached.map(attachedRow)}
          {offered.map((s) => (
            <Row
              key={s.skill_id}
              name={s.skill_id}
              version={s.published!.version}
              checked={false}
              disabled={locked || full}
              onToggle={() => set([...attached, { id: s.skill_id, version: s.published!.version }])}
              description={s.published!.description}
              tools={s.published!.tools}
            />
          ))}
        </ul>
      ) : skills.data !== undefined ? (
        <p className="text-meta text-foreground-secondary">
          No published skill yet. Import one on the Skills page and publish it.
        </p>
      ) : null}
      {full ? (
        <p className="text-caption text-muted-foreground">
          A step attaches at most {MAX_SKILLS_PER_NODE} skills.
        </p>
      ) : null}
      {rawErrors?.length ? (
        <p id={errorId(fieldPathId.$id)} role="alert" className="text-caption text-status-failed">
          {rawErrors[0]}
        </p>
      ) : null}
    </fieldset>
  );
}

import { BookOpenIcon } from "lucide-react";

import type { SkillLoad, SkillPin, Step, ToolTurn } from "../timeline";

/** Whether the step loaded the skill: a `skills.load` that was answered, or its event. */
function loaded(step: Pick<Step, "turns" | "skillLoads">, id: string): boolean {
  return (
    step.skillLoads.some((l) => l.skill === id && l.tool === "skills.load") ||
    step.turns.some(
      (t): t is ToolTurn =>
        t.kind === "tool" &&
        t.name === "skills.load" &&
        (t.arguments as { name?: unknown } | null)?.name === id &&
        (t.skill?.loaded === true || t.status === "completed"),
    )
  );
}

/**
 * The skills an agent's step was pinned to (15.3): "Skills module-brief v2", and once the step
 * has ended, "not loaded" for one it never loaded. Under it, each load or file read that no tool
 * call shows. Names and paths are text a person wrote, shown as text.
 */
export function SkillsNote({
  step,
}: {
  step: Pick<Step, "skills" | "skillLoads" | "turns" | "status">;
}) {
  if (step.skills.length === 0 && step.skillLoads.length === 0) return null;
  const ended = step.status !== "running" && step.status !== "waiting";
  return (
    <div className="flex min-w-0 flex-col gap-1 text-meta text-muted-foreground">
      {step.skills.length > 0 ? (
        <p
          data-testid="skills-note"
          className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1"
        >
          <span>Skills</span>
          {step.skills.map((pin: SkillPin) => (
            <span key={pin.id} className="flex min-w-0 items-center gap-1.5">
              <span className="truncate font-mono text-foreground-secondary">{pin.id}</span>
              <span className="shrink-0 text-foreground-secondary">v{pin.version}</span>
              {ended && !loaded(step, pin.id) ? <span className="shrink-0">not loaded</span> : null}
            </span>
          ))}
        </p>
      ) : null}
      {step.skillLoads.map((load) => (
        <SkillLoadLine key={load.seq} load={load} />
      ))}
    </div>
  );
}

function SkillLoadLine({ load }: { load: SkillLoad }) {
  const read = load.tool === "skills.read_file";
  const version = load.version === null ? "" : ` v${load.version}`;
  return (
    <p data-testid="skill-load" className="flex min-w-0 flex-wrap items-center gap-x-1.5">
      <BookOpenIcon aria-hidden="true" className="size-3.5 shrink-0" />
      <span>{read ? "Read" : "Loaded the skill"}</span>
      <span className="min-w-0 font-mono break-all text-foreground-secondary">
        {read ? load.path : load.skill}
      </span>
      {read ? (
        <span>
          of <span className="font-mono">{load.skill}</span>
          {version}
        </span>
      ) : (
        <span>{version.trim()}</span>
      )}
      {load.cut ? <span>(cut)</span> : null}
    </p>
  );
}

import type { SkillVersion } from "./api";

export type FileChange = { path: string; change: "added" | "removed" | "changed" };

export interface Changes {
  description: boolean;
  body: boolean;
  tools: { added: string[]; removed: string[] };
  files: FileChange[];
}

/** What changed from `before` to `after`. Files with the same `sha256` are equal. */
export function changesBetween(before: SkillVersion, after: SkillVersion): Changes {
  const was = new Map(before.files.map((f) => [f.path, f.sha256]));
  const now = new Map(after.files.map((f) => [f.path, f.sha256]));
  const files: FileChange[] = [];
  for (const path of [...new Set([...was.keys(), ...now.keys()])].sort()) {
    if (!was.has(path)) files.push({ path, change: "added" });
    else if (!now.has(path)) files.push({ path, change: "removed" });
    else if (was.get(path) !== now.get(path)) files.push({ path, change: "changed" });
  }
  return {
    description: before.description !== after.description,
    body: before.body !== after.body,
    tools: {
      added: after.tools.filter((t) => !before.tools.includes(t)),
      removed: before.tools.filter((t) => !after.tools.includes(t)),
    },
    files,
  };
}

export const noChanges = (c: Changes) =>
  !c.description && !c.body && !c.tools.added.length && !c.tools.removed.length && !c.files.length;

/** What a version is compared with when nothing is chosen: the highest published version other
 * than it, else the one before it, else any other. */
export function defaultAgainst(
  versions: readonly Pick<SkillVersion, "version" | "published_at">[],
  selected: number,
): number | null {
  const others = versions.filter((v) => v.version !== selected);
  const highest = (list: typeof others) =>
    list.length ? Math.max(...list.map((v) => v.version)) : null;
  return (
    highest(others.filter((v) => v.published_at !== null)) ??
    highest(others.filter((v) => v.version < selected)) ??
    highest(others)
  );
}

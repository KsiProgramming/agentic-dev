/**
 * Turns what a person picked (one `SKILL.md`, or a folder that holds one) into the import
 * request's parts. A folder keeps its relative paths; the web does not parse the `SKILL.md`.
 * Pure but for reading the files.
 */

import {
  SKILL_FILE_BYTES,
  SKILL_FILES_BYTES,
  SKILL_FILES_MAX,
  SKILL_MD_BYTES,
  SKILL_PATH_CAP,
} from "./limits";

export interface PickedFile {
  path: string;
  content: string;
  size: number;
}

export interface Refused {
  path: string;
  reason: string;
}

export interface SkillBundle {
  /** The `SKILL.md`'s text; null when there is none, with `problem` saying why. */
  skillMd: { content: string; size: number } | null;
  files: PickedFile[];
  /** Left out on purpose (`.git`, `.DS_Store`): the import goes on without them. */
  leftOut: string[];
  /** What cannot be sent: the import waits until the folder has none. */
  refused: Refused[];
  problem: string | null;
}

const isSkillMd = (path: string) => path.toLowerCase() === "skill.md";

/** The path under the chosen folder: its own name is stripped. */
function relativePath(file: File): string {
  const raw = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
  if (!raw) return file.name;
  return raw.split("/").slice(1).join("/") || file.name;
}

const leftOutPath = (path: string) => {
  const parts = path.split("/");
  return parts.some((p) => p.toLowerCase() === ".git") || parts[parts.length - 1] === ".DS_Store";
};

const kb = (bytes: number) => `${Math.round(bytes / 1024)} KB`;

/** The text of `file`, or null when it is not UTF-8 text: `File.text()` would replace the bad
 * bytes and store a broken file. */
async function textOf(file: File): Promise<string | null> {
  const bytes = await file.arrayBuffer();
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    return null;
  }
  return text.includes("\u0000") ? null : text;
}

const NOT_TEXT = "Not UTF-8 text";

export async function readSkillFiles(picked: readonly File[]): Promise<SkillBundle> {
  const bundle: SkillBundle = {
    skillMd: null,
    files: [],
    leftOut: [],
    refused: [],
    problem: null,
  };
  const folder = picked.some(
    (f) => !!(f as File & { webkitRelativePath?: string }).webkitRelativePath,
  );
  const entries = picked.map((file) => ({ file, path: relativePath(file) }));
  const roots = entries.filter((e) => isSkillMd(e.path));
  if (roots.length === 0) {
    bundle.problem = folder
      ? "The folder has no SKILL.md at its top level."
      : "Choose a file named SKILL.md, or a folder that holds one.";
    return bundle;
  }
  if (roots.length > 1) {
    bundle.problem = "There are two SKILL.md files at the top level. Keep one.";
    return bundle;
  }
  const [root] = roots;
  if (root!.file.size > SKILL_MD_BYTES) {
    bundle.refused.push({ path: "SKILL.md", reason: `Larger than ${kb(SKILL_MD_BYTES)}` });
  } else {
    const content = await textOf(root!.file);
    if (content === null) bundle.refused.push({ path: "SKILL.md", reason: NOT_TEXT });
    else bundle.skillMd = { content, size: root!.file.size };
  }

  const rest = entries
    .filter((e) => e !== root)
    .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const kept = rest.filter((e) => {
    if (leftOutPath(e.path)) {
      bundle.leftOut.push(e.path);
      return false;
    }
    return true;
  });
  if (kept.length > SKILL_FILES_MAX) {
    bundle.problem = `A skill holds at most ${SKILL_FILES_MAX} files besides SKILL.md; this folder has ${kept.length}.`;
    return bundle;
  }
  let total = 0;
  for (const { file, path } of kept) {
    if (path.length > SKILL_PATH_CAP) {
      bundle.refused.push({ path, reason: `Path longer than ${SKILL_PATH_CAP} characters` });
      continue;
    }
    if (file.size > SKILL_FILE_BYTES) {
      bundle.refused.push({ path, reason: `Larger than ${kb(SKILL_FILE_BYTES)}` });
      continue;
    }
    total += file.size;
    if (total > SKILL_FILES_BYTES) {
      bundle.refused.push({ path, reason: `The files are larger than ${kb(SKILL_FILES_BYTES)}` });
      continue;
    }
    const content = await textOf(file);
    if (content === null) bundle.refused.push({ path, reason: NOT_TEXT });
    else bundle.files.push({ path, content, size: file.size });
  }
  return bundle;
}

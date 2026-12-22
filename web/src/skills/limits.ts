/** The caps of `agentic_runtime.skills` (15.3), checked before a file is read; the server
 * checks them again and is the only judge of a `SKILL.md`. */
export const SKILL_FILES_MAX = 50;
export const SKILL_FILE_BYTES = 256 * 1024;
export const SKILL_FILES_BYTES = 2 * 1024 * 1024;
export const SKILL_PATH_CAP = 256;
/** The most bytes a `SKILL.md` can be: its body and frontmatter caps, four bytes a character. */
export const SKILL_MD_BYTES = (32_000 + 8_000) * 4;
export const MAX_SKILLS_PER_NODE = 8;

import { specFileError, toSpecFile, type SpecFileValues } from "@/runs/new-run/spec-file-field";

/** The largest goal file a draft or a chat turn takes (9.11), as the API checks it. */
export const MAX_GOAL_FILE_BYTES = 64 * 1024;

/** Why the goal file cannot be sent as it is, or null: the API's rules, checked first here. */
export function goalFileError(values: SpecFileValues): string | null {
  return specFileError(values, MAX_GOAL_FILE_BYTES);
}

/** The `goal_file` of `POST /architect/drafts` and of a chat turn: the same shape as a run's
 * spec file. */
export const toGoalFile = toSpecFile;

/** The refusal codes the API gives a goal file (9.11), which belong on the file's own field. */
export const GOAL_FILE_REFUSALS = [
  "spec_file_invalid",
  "goal_file_too_large",
  "path_invalid",
  "path_not_found",
  "not_a_file",
  "github_not_connected",
];

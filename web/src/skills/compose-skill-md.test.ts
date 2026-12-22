import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test } from "vitest";

import { composeSkillMd } from "./compose-skill-md";

interface Case {
  name: string;
  description: string;
  body: string;
  skill_md: string;
}

// Read, not imported: the web image builds without the repo's `schemas/`. The API's test sends the
// same files and reads the same name, description and body back.
const cases = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/skill-md-cases.json"), "utf8"),
) as Case[];

test.each(cases)("$name composes as the API reads it", (skill) => {
  expect(composeSkillMd(skill)).toBe(skill.skill_md);
});

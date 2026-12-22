import { expect, test } from "vitest";

import cases from "../../../schemas/fixtures/skill-md-cases.json";

import { composeSkillMd } from "./compose-skill-md";

// The API's test sends the same files and reads the same name, description and body back.
test.each(cases)("$name composes as the API reads it", (skill) => {
  expect(composeSkillMd(skill)).toBe(skill.skill_md);
});

import { expect, type APIRequestContext } from "@playwright/test";

import { apiURL, e2eWorkspaceId } from "./workspace";

/** A published skill for the screens that only show skills (a11y, layout). Made once per stack;
 * a second call keeps it. */
export const SHOWN_SKILL = "e2e-shown-skill";

export async function ensureShownSkill(request: APIRequestContext): Promise<string> {
  const params = { workspace_id: e2eWorkspaceId() };
  const created = await request.post(`${apiURL}/skills`, {
    params,
    data: {
      skill_md: [
        "---",
        `name: ${SHOWN_SKILL}`,
        'description: "How the team writes a brief of a module. Use when asked for one."',
        "---",
        "",
        "# Module brief",
        "",
        "Read `references/template.md`, then follow it.",
        "",
      ].join("\n"),
      files: [{ path: "references/template.md", content: "## Purpose\n\n## Owner\n" }],
      tools: ["repo.read_file"],
    },
  });
  expect([201, 409], await created.text()).toContain(created.status());
  if (created.status() === 201) {
    const published = await request.post(`${apiURL}/skills/${SHOWN_SKILL}/publish`, {
      params,
      data: { version: 1 },
    });
    expect(published.status(), await published.text()).toBe(200);
  }
  return SHOWN_SKILL;
}

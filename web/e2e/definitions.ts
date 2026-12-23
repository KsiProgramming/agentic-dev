import { expect, type APIRequestContext } from "@playwright/test";

import { apiURL, e2eWorkspaceId } from "./workspace";

/** Files the stack's fake drafting agent (`fake_definitions.py`) reads: one tool per
 * `POST /path`, every other method listed as not draftable; the first heading names a skill. */
export function toolFile(stamp: number | string, base = "https://defs.e2e.example"): string {
  return [
    "# E2E service",
    "",
    `Base URL ${base} with a path argument. [fake:invented]`,
    "",
    "## Owner",
    "",
    `\`POST /owner_${stamp}\` says who owns a path. It changes nothing.`,
    "",
    "## Received",
    "",
    "`GET /received` lists what was sent.",
    "",
  ].join("\n");
}

export function skillFile(stamp: number | string): string {
  return `# E2E guide ${stamp}\n\nStart with the context, then the decision.\n`;
}

/** A finished draft of a file, made through the API, for the screens that only show one. */
export async function readyDraft(
  request: APIRequestContext,
  kind: "tool" | "skill",
): Promise<string> {
  const params = { workspace_id: e2eWorkspaceId() };
  const stamp = Date.now();
  const content = kind === "tool" ? toolFile(stamp) : skillFile(stamp);
  const created = await request.post(`${apiURL}/definition-drafts`, {
    params,
    data: { kind, file: { source: "upload", name: `e2e-${kind}.md`, content } },
  });
  expect(created.status(), await created.text()).toBe(202);
  const { id } = (await created.json()) as { id: string };
  await expect
    .poll(
      async () => {
        const read = await request.get(`${apiURL}/definition-drafts/${id}`, { params });
        return ((await read.json()) as { status: string }).status;
      },
      { timeout: 60_000 },
    )
    .toBe("ready");
  return id;
}

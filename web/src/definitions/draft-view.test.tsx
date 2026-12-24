import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";

import type { Definition } from "./api";
import { DefinitionDraftView } from "./draft-view";
import { DRAFT_ID, FILE_TEXT, Q, WS, definition, draftedTool } from "./fixtures";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

afterEach(() => vi.unstubAllGlobals());

const BASE = `/definition-drafts/${DRAFT_ID}`;

function show(draft: Definition, routes: Routes = {}, text = FILE_TEXT) {
  stubApi({
    [`GET ${BASE}?${Q}`]: () => json(200, draft),
    [`GET ${BASE}/file?${Q}`]: () => json(200, { name: draft.file.name, text }),
    [`GET ${BASE}/events?${Q}`]: () => json(200, { items: [] }),
    ...routes,
  });
  renderWithQueries(
    <DefinitionDraftView draftId={DRAFT_ID} workspaceId={WS} baseUrl="http://api.test" />,
  );
}

test("it lists the drafted tools and, in words, what cannot be a tool", async () => {
  show(
    definition({
      file: { ...definition().file, redactions: 1 },
      tools: {
        tools: [draftedTool(), draftedTool({ id: "notes", path: "/notes" })],
        not_drafted: [
          {
            title: "Received",
            method: "GET",
            path: "/received",
            reason: "method_not_post",
            sections: ["§1.1"],
          },
        ],
        rejected: [],
      },
      saved: { notes: { kind: "tool", id: "notes_2", version: 1 } },
    }),
  );

  const tools = await screen.findAllByTestId("drafted-tool");
  expect(tools).toHaveLength(2);
  expect(await within(tools[0]).findByText("From §1.1 Owner")).toBeDefined();
  expect(within(tools[0]).getByRole("button", { name: /^Open in form/ })).toBeDefined();
  // A saved one links to what it became instead.
  expect(within(tools[1]).queryByRole("button")).toBeNull();
  expect(within(tools[1]).getByRole("link").getAttribute("href")).toBe("/tools/notes_2");

  const others = screen.getByRole("list", { name: "Cannot be a tool" });
  expect(others.textContent).toContain("Only a POST endpoint can be a team tool.");
  expect(others.textContent).not.toContain("method_not_post");
  expect(screen.getByTestId("redactions").textContent).toContain("1 token-shaped value was");
});

test("a file that gives nothing says so and offers to try again", async () => {
  show(definition({ status: "nothing_found", tools: null }));
  expect((await screen.findByTestId("definition-outcome")).textContent).toContain(
    "describes no endpoint",
  );
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(screen.getByTestId("definition-draft-sheet")).toBeDefined();
});

test("a drafted skill and the file are drawn without raw HTML or images", async () => {
  const hostile = "<img src=x onerror=alert(1)> ![p](https://evil.test/p.png)";
  show(
    definition({
      kind: "skill",
      tools: null,
      skill: {
        name: "brief",
        description: hostile,
        body: `# Brief\n\n${hostile}`,
        tools: ["repo.read_file"],
        sections: [],
      },
    }),
    {},
    `# File\n\n${hostile}`,
  );
  const skill = await screen.findByTestId("drafted-skill");
  expect(skill.textContent).toContain(hostile.slice(0, 20));
  fireEvent.click(await screen.findByRole("button", { name: /The file/ }));
  expect(document.querySelector("img")).toBeNull();
});

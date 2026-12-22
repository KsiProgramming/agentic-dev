import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";

import { NODE_TYPES, Q, version } from "./fixtures";
import { ImportSheet } from "./import-sheet";

afterEach(() => vi.unstubAllGlobals());

const NODES = { [`GET /node-types?${Q}`]: () => json(200, NODE_TYPES) };

function show(routes: Routes, props: { skillId?: string } = {}) {
  const fetch = stubApi({ ...NODES, ...routes });
  const onImported = vi.fn();
  renderWithQueries(
    <ImportSheet
      open
      onOpenChange={() => undefined}
      workspaceId={Q.split("=")[1]!}
      baseUrl="http://api.test"
      onImported={onImported}
      {...props}
    />,
  );
  return { fetch, onImported };
}

function choose(files: File[], label = "Skill folder") {
  fireEvent.change(screen.getByLabelText(label), { target: { files } });
}

function folderFile(path: string, content: string) {
  const file = new File([content], path.split("/").at(-1)!);
  Object.defineProperty(file, "webkitRelativePath", { value: path });
  return file;
}

const FOLDER = () => [
  folderFile("brief/SKILL.md", "---\nname: module-brief\n---\nbody"),
  folderFile("brief/references/template.md", "# T"),
  folderFile("brief/.git/HEAD", "ref"),
];

const importButton = () => screen.getByRole("button", { name: /^Import (skill|version)$/ });

test("the files are listed before sending, with sizes and what is left out, then sent", async () => {
  let body: unknown;
  const { onImported } = show({
    [`POST /skills?${Q}`]: async (request) => {
      body = await request.json();
      return json(201, version());
    },
  });
  choose(FOLDER());

  const list = await screen.findByRole("list", { name: "Files to import" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(2);
  expect(list.textContent).toContain("3 bytes");
  expect(screen.getByText(/Left out:/).textContent).toContain(".git/HEAD");

  fireEvent.click(await screen.findByRole("checkbox", { name: "repo.read_file" }));
  expect(screen.queryByRole("checkbox", { name: "custom.lookup" })).toBeNull();
  fireEvent.click(importButton());

  await waitFor(() => expect(onImported).toHaveBeenCalled());
  expect(body).toEqual({
    skill_md: "---\nname: module-brief\n---\nbody",
    files: [{ path: "references/template.md", content: "# T" }],
    tools: ["repo.read_file"],
  });
});

test("a refused file blocks the import and is named", async () => {
  show({});
  const bad = folderFile("brief/logo.png", "a\u0000b");
  choose([...FOLDER(), bad]);

  const refused = await screen.findByRole("list", { name: "Refused files" });
  expect(refused.textContent).toContain("logo.png: Not UTF-8 text");
  expect((importButton() as HTMLButtonElement).disabled).toBe(true);
});

test.each([
  ["skill_md_invalid", 422, "skill_md"],
  ["skill_name_invalid", 422, "skill_md"],
  ["skill_name_mismatch", 422, "skill_md"],
  ["skill_description_missing", 422, "skill_md"],
  ["skill_path_invalid", 422, "files"],
  ["skill_file_not_text", 422, "files"],
  ["unknown_tool", 422, null],
  ["skill_too_large", 422, "form"],
])("the server's %s shows on its part", async (code, status, part) => {
  show({
    [`POST /skills?${Q}`]: () => json(status, { detail: { code, message: `Refused: ${code}` } }),
  });
  choose(FOLDER());
  await screen.findByRole("list", { name: "Files to import" });
  fireEvent.click(importButton());

  const message = await screen.findByText(`Refused: ${code}`);
  if (part === null) {
    expect(message.closest("fieldset")?.textContent).toContain("Tools this skill needs");
  } else {
    expect(message.closest("[data-part]")?.getAttribute("data-part")).toBe(part);
  }
});

test("a skill that exists is offered as its next version, with the previous tools", async () => {
  let body: unknown;
  const { onImported } = show({
    [`POST /skills?${Q}`]: () =>
      json(409, {
        detail: { code: "skill_exists", message: "already exists", skill_id: "module-brief" },
      }),
    [`GET /skills/module-brief/versions?${Q}`]: () =>
      json(200, { items: [version({ version: 3, tools: ["repo.search"] })] }),
    [`POST /skills/module-brief/versions?${Q}`]: async (request) => {
      body = await request.json();
      return json(201, version({ version: 4 }));
    },
  });
  choose(FOLDER());
  await screen.findByRole("list", { name: "Files to import" });
  fireEvent.click(importButton());
  fireEvent.click(await screen.findByRole("button", { name: "Import as a new version" }));

  await waitFor(() =>
    expect(screen.getByRole("checkbox", { name: "repo.search" }).getAttribute("aria-checked")).toBe(
      "true",
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "Import version" }));
  await waitFor(() => expect(onImported).toHaveBeenCalled());
  expect((body as { tools: string[] }).tools).toEqual(["repo.search"]);
});

test("a new version waits for the previous tools and never drops them when they fail", async () => {
  show(
    { [`GET /skills/module-brief/versions?${Q}`]: () => json(500, { detail: "boom" }) },
    { skillId: "module-brief" },
  );
  choose(FOLDER());
  await screen.findByRole("list", { name: "Files to import" });

  await screen.findByText(/tools of the previous version/, {}, { timeout: 8000 });
  expect((importButton() as HTMLButtonElement).disabled).toBe(true);
  // Choosing them by hand is a choice: the import goes on.
  fireEvent.click(await screen.findByRole("checkbox", { name: "repo.search" }));
  expect((importButton() as HTMLButtonElement).disabled).toBe(false);
}, 15_000);

test("a new version of a skill starts from its latest version's tools", async () => {
  show(
    {
      [`GET /skills/module-brief/versions?${Q}`]: () =>
        json(200, { items: [version({ version: 2, tools: ["repo.search"] })] }),
    },
    { skillId: "module-brief" },
  );

  await waitFor(() =>
    expect(screen.getByRole("checkbox", { name: "repo.search" }).getAttribute("aria-checked")).toBe(
      "true",
    ),
  );
});

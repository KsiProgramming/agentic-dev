import { onlineManager } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";
import type { DiffViewProps } from "@/runs/console/diff-view";

import { changesBetween, defaultAgainst } from "./compare";
import { NODE_TYPES, Q, version } from "./fixtures";
import { SkillView } from "./skill-view";

const nav = vi.hoisted(() => ({ replace: vi.fn(), search: "" }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/skills/module-brief",
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
// Monaco needs a real browser.
vi.mock("@/runs/console/diff-view", () => ({
  default: (props: DiffViewProps) => (
    <pre aria-label={props.labels.modified}>{`${props.original}>>>${props.modified}`}</pre>
  ),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));

beforeEach(() => {
  nav.replace.mockReset();
  nav.search = "";
});
afterEach(() => vi.unstubAllGlobals());

const V1 = version({ published_at: "2026-12-20T10:00:00Z" });
const V2 = version({
  version: 2,
  description: "Write a better brief.",
  body: "# Brief v2",
  files: [
    { path: "references/template.md", size: 12, sha256: "bbb" },
    { path: "scripts/check.sh", size: 4, sha256: "ccc" },
  ],
  tools: ["repo.search"],
});

const VERSIONS = `GET /skills/module-brief/versions?${Q}`;
const file = (path: string, v: number) =>
  `GET /skills/module-brief/files/${encodeURIComponent(path)}?${Q}&version=${v}`;
const text = (body: string) => () => new Response(body, { status: 200 });

function show(routes: Routes, items = [V2, V1]) {
  const fetch = stubApi({
    [VERSIONS]: () => json(200, { items }),
    [`GET /node-types?${Q}`]: () => json(200, NODE_TYPES),
    ...routes,
  });
  renderWithQueries(<SkillView skillId="module-brief" baseUrl="http://api.test" />);
  return fetch;
}

test("a draft reads Draft and a published version Published, from published_at", async () => {
  show({});
  const list = await screen.findByRole("list", { name: "Versions" });
  const [two, one] = within(list).getAllByRole("button");
  expect(two!.textContent).toContain("Draft");
  expect(two!.textContent).not.toContain("Published");
  expect(one!.textContent).toContain("Published");
  // The newest is selected and can be published.
  expect(two!.getAttribute("aria-current")).toBe("true");
  expect((screen.getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled).toBe(
    false,
  );
});

test("the contents show raw HTML of the body as text, never as elements", async () => {
  show({}, [version({ body: "<img src=x onerror=alert(1)>\n\nTell <!-- hidden --> me" })]);
  const contents = await screen.findByTestId("skill-contents");
  expect(contents.querySelector("img")).toBeNull();
  await waitFor(() => expect(contents.textContent).toContain("<!-- hidden -->"));
});

test("a file opens as text, loaded only then", async () => {
  const fetch = show({ [file("references/template.md", 1)]: text("plain") }, [
    version({ files: [{ path: "references/template.md", size: 5, sha256: "a" }] }),
  ]);
  const files = await screen.findByRole("list", { name: "Files" });
  expect(requested(fetch).some((r) => r.includes("/files/"))).toBe(false);
  fireEvent.click(within(files).getByRole("button"));
  await within(files).findByText("plain");
});

test("publishing says drafts can no longer be attached and offers to compare", async () => {
  show({
    [`POST /skills/module-brief/publish?${Q}`]: () => json(200, V2),
    [`GET /skills?${Q}`]: () => json(200, { items: [] }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Publish" }));
  const dialog = await screen.findByRole("alertdialog");
  expect(dialog.textContent).toContain("its drafts can no longer be attached");
  fireEvent.click(within(dialog).getByRole("button", { name: /Compare with v1/ }));
  expect(nav.replace).toHaveBeenLastCalledWith(
    "/skills/module-brief?tab=compare&against=1",
    expect.anything(),
  );
});

test("compare lists added and changed parts and shows one in the diff", async () => {
  nav.search = "tab=compare";
  show({
    [file("references/template.md", 1)]: text("old template"),
    [file("references/template.md", 2)]: text("new template"),
    [file("scripts/check.sh", 2)]: text("echo"),
  });

  const view = await screen.findByTestId("compare-view");
  const changes = await within(view).findByRole("list", { name: "Changes" });
  expect(
    within(changes)
      .getAllByRole("button")
      .map((b) => b.textContent),
  ).toEqual([
    "DescriptionChanged",
    "InstructionsChanged",
    "references/template.mdChanged",
    "scripts/check.shAdded",
  ]);
  const tools = within(view).getByRole("region", { name: "Needed tools" });
  expect(tools.textContent).toContain("Added repo.search");
  expect(tools.textContent).toContain("Removed repo.read_file");

  fireEvent.click(within(changes).getByRole("button", { name: /template/ }));
  await within(view).findByText("old template>>>new template");
  fireEvent.click(within(changes).getByRole("button", { name: /check.sh/ }));
  await within(view).findByText(">>>echo");
});

test("equal versions have no differences", async () => {
  nav.search = "tab=compare";
  show({}, [version({ version: 2 }), V1]);
  await screen.findByText("No differences.");
});

test("changes: removed files, equal files and a change of tools only", () => {
  const a = version({ files: [{ path: "x", size: 1, sha256: "1" }] });
  const gone = changesBetween(a, version({ files: [] }));
  expect(gone.files).toEqual([{ path: "x", change: "removed" }]);
  const toolsOnly = changesBetween(a, { ...a, tools: [] });
  expect(toolsOnly).toEqual({
    description: false,
    body: false,
    tools: { added: [], removed: ["repo.read_file"] },
    files: [],
  });
  expect(defaultAgainst([V1, V2], 2)).toBe(1);
  expect(defaultAgainst([V1, V2], 1)).toBe(2);
  expect(defaultAgainst([V1], 1)).toBeNull();
});

test("used by lists workflows, pins and a newer version, and says what is counted", async () => {
  nav.search = "tab=used-by";
  show({
    [`GET /skills/module-brief/used-by?${Q}`]: () =>
      json(200, {
        items: [
          {
            workflow_id: "docs",
            name: "Docs",
            latest_version: 3,
            nodes: [{ node_id: "writer", version: 0 }],
          },
        ],
      }),
  });
  const list = await screen.findByRole("list", { name: "Workflows that use it" });
  expect(within(list).getByRole("link", { name: "writer" }).getAttribute("href")).toBe(
    "/workflows/docs?node=writer",
  );
  expect(list.textContent).toContain("v0 pinned");
  expect(list.textContent).toContain("v1 available");
  expect(screen.getByText(/older versions are not/)).toBeTruthy();
});

test("editing sends every untouched file again, unchanged", async () => {
  let body: { skill_md: string; files: { path: string; content: string }[]; tools: string[] };
  show(
    {
      // A byte order mark is part of the file: it goes back as it came.
      [file("references/template.md", 2)]: text("\uFEFFline one\r\nline two"),
      [file("scripts/check.sh", 2)]: text("echo"),
      [`POST /skills/module-brief/versions?${Q}`]: async (request) => {
        body = await request.json();
        return json(201, version({ version: 3 }));
      },
      [`GET /skills?${Q}`]: () => json(200, { items: [] }),
    },
    [V2, V1],
  );
  fireEvent.click(await screen.findByRole("button", { name: "Edit as new version" }));
  const sheet = await screen.findByTestId("edit-sheet");
  fireEvent.change(await within(sheet).findByLabelText("Description"), {
    target: { value: 'New: "quoted"' },
  });
  fireEvent.click(within(sheet).getByRole("button", { name: "Save as new version" }));

  await waitFor(() => expect(nav.replace).toHaveBeenCalled());
  expect(body!.files).toEqual([
    { path: "references/template.md", content: "\uFEFFline one\r\nline two" },
    { path: "scripts/check.sh", content: "echo" },
  ]);
  expect(body!.tools).toEqual(["repo.search"]);
  expect(body!.skill_md).toContain('description: "New: \\"quoted\\""');
});

test("a version imported by someone else does not restart an open edit", async () => {
  const items = [V2, V1];
  const fetch = show(
    {
      [file("references/template.md", 2)]: text("t"),
      [file("scripts/check.sh", 2)]: text("echo"),
    },
    items,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Edit as new version" }));
  const sheet = await screen.findByTestId("edit-sheet");
  fireEvent.change(await within(sheet).findByLabelText("Description"), {
    target: { value: "Half typed" },
  });
  items.unshift(version({ version: 3 }));
  const asked = () => requested(fetch).filter((r) => r.endsWith(`/versions?${Q}`)).length;
  const before = asked();
  act(() => {
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  });
  await waitFor(() => expect(asked()).toBeGreaterThan(before));
  await screen.findByRole("list", { name: "Versions", hidden: true });
  await waitFor(() => expect(document.body.textContent).toContain("v3"));
  expect(within(sheet).getByLabelText("Description")).toHaveProperty("value", "Half typed");
});

test("a file that does not load blocks saving", async () => {
  show({
    [file("references/template.md", 2)]: text("ok"),
    [file("scripts/check.sh", 2)]: () => json(500, { detail: "boom" }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Edit as new version" }));
  const sheet = await screen.findByTestId("edit-sheet");
  await within(sheet).findByText(/Saving now would drop a file/, {}, { timeout: 5000 });
  expect(
    (within(sheet).getByRole("button", { name: "Save as new version" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
});

test("closing an edit with changes asks first", async () => {
  show({}, [version({ files: [] })]);
  fireEvent.click(await screen.findByRole("button", { name: "Edit as new version" }));
  const sheet = await screen.findByTestId("edit-sheet");
  fireEvent.change(within(sheet).getByLabelText("Description"), { target: { value: "x" } });
  fireEvent.click(within(sheet).getByRole("button", { name: "Cancel" }));
  const ask = await screen.findByRole("alertdialog");
  fireEvent.click(within(ask).getByRole("button", { name: "Keep editing" }));
  expect(within(screen.getByTestId("edit-sheet")).getByLabelText("Description")).toHaveProperty(
    "value",
    "x",
  );
});

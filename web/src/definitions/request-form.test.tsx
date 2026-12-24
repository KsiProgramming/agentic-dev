import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";

import { DraftRequestForm } from "./request-form";
import { Q, WS, definition } from "./fixtures";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

afterEach(() => vi.unstubAllGlobals());

const CREATE = `POST /definition-drafts?${Q}`;

function show(create: Routes[string]) {
  const onStarted = vi.fn();
  const onImport = vi.fn();
  // What the form reads to offer repos and a provider is not what is tested here.
  const other = () => json(404, { detail: "none" });
  const routes: Routes = new Proxy<Routes>(
    { [CREATE]: create },
    { get: (found, key: string) => found[key] ?? other },
  );
  const fetch = stubApi(routes);
  renderWithQueries(
    <DraftRequestForm
      workspaceId={WS}
      baseUrl="http://api.test"
      kind="skill"
      onStarted={onStarted}
      onImport={onImport}
    />,
  );
  return { fetch, onStarted, onImport };
}

async function upload(text: string) {
  const file = new File([text], "guide.md", { type: "text/markdown" });
  Object.defineProperty(file, "text", { value: async () => text });
  fireEvent.change(screen.getByLabelText("Markdown file: Markdown file"), {
    target: { files: [file] },
  });
  await screen.findByText(/guide\.md/);
}

const ask = () => fireEvent.click(screen.getByRole("button", { name: "Draft from this file" }));

test("it sends the file, the line and the provider", async () => {
  const { fetch, onStarted } = show(() => json(202, definition({ kind: "skill" })));
  await upload("# Guide");
  fireEvent.change(screen.getByLabelText("What to draft (optional)"), {
    target: { value: " reviews only " },
  });
  ask();

  await waitFor(() => expect(onStarted).toHaveBeenCalled());
  const call = fetch.mock.calls.find(([r]) => r.method === "POST")!;
  expect(await call[0].clone().json()).toEqual({
    kind: "skill",
    file: { source: "upload", name: "guide.md", content: "# Guide" },
    note: "reviews only",
    provider: "claude",
  });
});

test("a file that is already a SKILL.md offers Import instead", async () => {
  const { onImport, onStarted } = show(() =>
    json(422, { detail: { code: "already_a_skill", message: "already a skill" } }),
  );
  await upload("---\nname: x\n---\n");
  ask();

  fireEvent.click(await screen.findByRole("button", { name: "Import it" }));
  expect(onImport).toHaveBeenCalled();
  expect(onStarted).not.toHaveBeenCalled();
});

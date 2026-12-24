import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID as WS } from "@/workspace";

import { CaptureSheet } from "./capture-sheet";
import { captured, promptVersion } from "./fixtures";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/dynamic", () => ({ default: () => () => <div>diff</div> }));

afterEach(() => vi.unstubAllGlobals());

const Q = `workspace_id=${WS}`;
const CAPTURE = `POST /tool-connections/team-mcp/prompt-captures?${Q}`;

function show(routes: Routes, base?: ReturnType<typeof promptVersion>) {
  const fetch = stubApi(routes);
  const onOpenChange = vi.fn();
  const onSaved = vi.fn();
  renderWithQueries(
    <CaptureSheet
      open
      onOpenChange={onOpenChange}
      onSaved={onSaved}
      workspaceId={WS}
      baseUrl="http://api.test"
      connectionId="team-mcp"
      promptName="review"
      base={base}
    />,
  );
  return { fetch, onOpenChange, onSaved };
}

const bodies = async (fetch: ReturnType<typeof stubApi>, path: string) =>
  Promise.all(
    fetch.mock.calls
      .filter(([r]) => r.method === "POST" && r.url.includes(path))
      .map(([r]) => r.clone().json() as Promise<Record<string, unknown>>),
  );

const textBox = () => screen.getByRole("textbox", { name: "Instructions" }) as HTMLTextAreaElement;

test("reports each argument, places a slot by hand, saves a draft and offers to publish", async () => {
  const { fetch } = show({
    [CAPTURE]: () => json(200, captured()),
    [`POST /prompts?${Q}`]: () => json(201, promptVersion()),
    [`POST /prompts/review/publish?${Q}`]: () =>
      json(200, promptVersion({ published: true, published_at: "2026-12-24T11:00:00Z" })),
  });
  const list = await screen.findByRole("list", { name: "Arguments" });
  const [area, tone] = within(list).getAllByRole("listitem");
  expect(area!.textContent).toContain("Slot placed");
  expect(area!.textContent).toContain("In the text once.");
  expect(tone!.textContent).toContain("Not found");
  expect(tone!.textContent).toContain("Not in the text now.");
  expect(screen.getByRole("list", { name: "Left out" }).textContent).toContain("image/png");
  // The server's text is text.
  expect(textBox().value).toContain("<img src=x onerror=alert(1)>");
  expect(document.querySelector("img")).toBeNull();

  // Over the selection.
  textBox().setSelectionRange(0, 6);
  fireEvent.select(textBox());
  fireEvent.click(screen.getByRole("button", { name: "Insert {{tone}}" }));
  expect(textBox().value.startsWith("{{tone}} {{area}}.")).toBe(true);
  expect(tone!.textContent).toContain("In the text once.");

  fireEvent.click(screen.getByRole("button", { name: "Save as draft" }));
  expect((await screen.findByRole("status")).textContent).toContain("saved as a draft");
  const [body] = await bodies(fetch, "/prompts?");
  expect(body).toMatchObject({
    id: "review",
    description: "Reviews an area.",
    arguments: [
      { name: "area", required: true },
      { name: "tone", required: false },
    ],
    source: { connection: "team-mcp", prompt: "review" },
  });
  expect(body!.text).toBe(textBoxValue);

  fireEvent.click(screen.getByRole("button", { name: "Publish v1" }));
  const dialog = await screen.findByRole("alertdialog", { name: "Publish v1 of review?" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Publish v1" }));
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("is published"));
});

const textBoxValue = "{{tone}} {{area}}. <img src=x onerror=alert(1)>";

test("a refused argument takes a sample value and is captured again", async () => {
  let asked = 0;
  const refused = captured({
    text: "",
    omitted: [],
    refusal: { code: "mcp_error", message: "area must be a path" },
    arguments: [{ name: "area", description: null, required: true, status: "refused" }],
  });
  const sampled = captured({
    text: "Review docs.",
    arguments: [{ name: "area", description: null, required: true, status: "sample" }],
  });
  const { fetch } = show({
    [CAPTURE]: () => json(200, ++asked === 1 ? refused : sampled),
  });
  expect((await screen.findByRole("alert")).textContent).toContain("area must be a path");
  expect(screen.queryByRole("textbox", { name: "Instructions" })).toBeNull();
  fireEvent.change(screen.getByRole("textbox", { name: "Sample value for area" }), {
    target: { value: "docs" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Capture again with samples" }));
  await waitFor(() => expect(textBox().value).toBe("Review docs."));
  expect((await bodies(fetch, "prompt-captures"))[1]).toEqual({
    prompt: "review",
    samples: { area: "docs" },
  });
  expect(screen.getByRole("list", { name: "Arguments" }).textContent).toContain("Sample sent");
});

test("an id that exists is said, with a way to it", async () => {
  show({
    [CAPTURE]: () => json(200, captured()),
    [`POST /prompts?${Q}`]: () =>
      json(409, { detail: { code: "prompt_exists", message: "prompt review already exists" } }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Save as draft" }));
  expect((await screen.findByRole("alert")).textContent).toContain("already exists");
  expect(screen.getByRole("link", { name: /Open review/ }).getAttribute("href")).toBe(
    "/tools/prompts/review",
  );
});

test("capturing again shows the changes before it saves the next version", async () => {
  const { fetch, onSaved } = show(
    {
      [CAPTURE]: () => json(200, captured({ text: "Review {{area}} well." })),
      [`POST /prompts/review/versions?${Q}`]: () => json(201, promptVersion({ version: 2 })),
    },
    promptVersion(),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Review changes" }));
  expect(screen.getByRole("list", { name: "Changes" }).textContent).toContain("Instructions");
  expect((await bodies(fetch, "/versions")).length).toBe(0);
  fireEvent.click(screen.getByRole("button", { name: "Save as draft" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  expect((await bodies(fetch, "/versions"))[0]).toMatchObject({ text: "Review {{area}} well." });
});

test("a failed capture offers a retry, and closing an edited text asks first", async () => {
  let asked = 0;
  const { onOpenChange } = show({
    [CAPTURE]: () =>
      ++asked === 1
        ? json(422, { detail: { code: "hidden_text", message: "the text holds HTML comments" } })
        : json(200, captured()),
  });
  expect((await screen.findByRole("alert")).textContent).toContain("HTML comments");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("textbox", { name: "Instructions" });
  fireEvent.change(textBox(), { target: { value: "changed" } });
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(onOpenChange).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
  expect(onOpenChange).toHaveBeenCalledWith(false);
});

test("capturing again over an edited text asks first", async () => {
  const sampled = captured({
    arguments: [{ name: "area", description: null, required: true, status: "sample" }],
  });
  const { fetch } = show({ [CAPTURE]: () => json(200, sampled) });
  await screen.findByRole("textbox", { name: "Instructions" });
  fireEvent.change(textBox(), { target: { value: "My own words." } });
  fireEvent.click(screen.getByRole("button", { name: "Capture again with samples" }));
  const dialog = await screen.findByRole("alertdialog", { name: "Capture again?" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
  expect(textBox().value).toBe("My own words.");
  expect(await bodies(fetch, "prompt-captures")).toHaveLength(1);
});

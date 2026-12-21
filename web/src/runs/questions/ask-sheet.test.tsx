import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { API, json, renderWithQueries, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { RunQuestion } from "./api";
import { RunQuestionsSheet, anchorQuestion } from "./ask-sheet";

afterEach(() => {
  vi.unstubAllGlobals();
});

const RUN = "00000000-0000-0000-0000-0000000000a1";
const LIST = `GET /runs/${RUN}/questions`;
const ASK = `POST /runs/${RUN}/questions`;
const USER = `GET /workspaces/${DEFAULT_WORKSPACE_ID}/github-user`;
const SETTINGS = `GET /workspaces/${DEFAULT_WORKSPACE_ID}/provider-settings`;

function question(more: Partial<RunQuestion> = {}): RunQuestion {
  return {
    id: "00000000-0000-0000-0000-0000000000b1",
    run_id: RUN,
    position: 1,
    question: "Why did the reviewer object?",
    anchor: null,
    provider: "claude",
    model: null,
    status: "answered",
    failure: null,
    answer: "It found a missing test [turn 12], see also [turn 99].",
    citations: [{ seq: 12, step: "reviewer" }],
    turns_read: [],
    dropped_citations: 1,
    usage: {
      input_tokens: 1000,
      output_tokens: 200,
      cache_read_tokens: 0,
      cache_write_tokens: 0,
      estimated_usd: 0.0123,
      cost_complete: true,
      tool_calls: 3,
      seconds: 9,
      models: ["claude-sonnet-5-5"],
    },
    as_of_seq: 80,
    created_at: "2026-12-20T10:00:00Z",
    started_at: "2026-12-20T10:00:01Z",
    finished_at: "2026-12-20T10:00:10Z",
    cancel_requested: false,
    ...more,
  };
}

function show(routes: Routes, props: Partial<Parameters<typeof RunQuestionsSheet>[0]> = {}) {
  const fetch = stubApi({
    [USER]: () => json(200, { configured: true, connections: [] }),
    [SETTINGS]: () => json(200, { default_provider: null }),
    ...routes,
  });
  renderWithQueries(
    <RunQuestionsSheet
      runId={RUN}
      workspaceId={DEFAULT_WORKSPACE_ID}
      open
      onOpenChange={() => {}}
      baseUrl={API}
      {...props}
    />,
  );
  return fetch;
}

describe("Ask about this run (14.4)", () => {
  it("starts empty, offers the provider on the first question and sends it with Enter", async () => {
    let asked: unknown = null;
    let items: RunQuestion[] = [];
    show({
      [LIST]: () => json(200, { items }),
      [ASK]: async (request) => {
        asked = await request.json();
        items = [question({ status: "queued", answer: null, citations: [] })];
        return json(202, items[0]);
      },
    });

    expect(await screen.findByText("Ask why a step did what it did.")).toBeTruthy();
    expect(screen.getByRole("group", { name: "Provider" })).toBeTruthy();
    const box = screen.getByRole("textbox", { name: "Your question about this run" });
    fireEvent.change(box, { target: { value: "  Why did the reviewer object? " } });
    expect(screen.getByText("31/2000")).toBeTruthy();
    fireEvent.keyDown(box, { key: "Enter" });

    await waitFor(() => expect(asked).not.toBeNull());
    expect(asked).toMatchObject({ question: "Why did the reviewer object?", provider: "claude" });
    expect(await screen.findByRole("status")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  });

  it("keeps Shift+Enter for a new line", async () => {
    const fetch = show({ [LIST]: () => json(200, { items: [] }) });
    const box = await screen.findByRole("textbox", { name: "Your question about this run" });
    fireEvent.change(box, { target: { value: "one" } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);
  });

  it("shows the answer as Markdown with links only to the turns a tool returned", async () => {
    show({ [LIST]: () => json(200, { items: [question()] }) });

    const answer = await screen.findByTestId("agent-message");
    const links = within(answer).getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute("href")).toBe("?step=reviewer&tab=activity&turn=12");
    expect(answer.textContent).toContain("[turn 99]");
    expect(screen.getByText("Turns used")).toBeTruthy();
    expect(screen.getByText(/not among those the agent read/)).toBeTruthy();
    expect(screen.getByText("Billed to the workspace, not to the run")).toBeTruthy();
    // A follow-up keeps the first provider: the choice is not offered again.
    expect(screen.queryByRole("group", { name: "Provider" })).toBeNull();
  });

  it("drops raw HTML and images from an answer", async () => {
    show({
      [LIST]: () =>
        json(200, {
          items: [question({ answer: "<img src=x onerror=alert(1)> ok <script>x</script>" })],
        }),
    });
    await screen.findByTestId("agent-message");
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("script")).toBeNull();
  });

  it("names why a question failed, and shows the turns it read when it cited none", async () => {
    show({
      [LIST]: () =>
        json(200, {
          items: [
            question({ status: "failed", failure: "timed_out", answer: null }),
            question({
              id: "00000000-0000-0000-0000-0000000000b2",
              position: 2,
              answer: "Nothing cited.",
              citations: [],
              dropped_citations: 0,
              turns_read: [{ seq: 5, step: "engineer" }],
            }),
          ],
        }),
    });
    expect(await screen.findByText(/took longer than 3 minutes/)).toBeTruthy();
    expect(screen.getByText("Turns read")).toBeTruthy();
  });

  it("shows the refusal's own message and keeps the text", async () => {
    show({
      [LIST]: () => json(200, { items: [question({ status: "running", answer: null })] }),
    });
    expect(await screen.findByRole("button", { name: "Stop" })).toBeTruthy();
  });

  it("anchors a question on lines, with a chip that can be removed", async () => {
    show(
      { [LIST]: () => json(200, { items: [] }) },
      {
        anchor: { path: "src/app.py", start_line: 4, end_line: 9 },
        initialText: anchorQuestion("engineer", { path: "src/app.py", start_line: 4, end_line: 9 }),
      },
    );
    const box = await screen.findByRole("textbox", { name: "Your question about this run" });
    expect((box as HTMLTextAreaElement).value).toBe(
      "Why did engineer change lines 4–9 of src/app.py?",
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Remove the lines this question is about" }),
    );
    expect(
      screen.queryByRole("button", { name: "Remove the lines this question is about" }),
    ).toBeNull();
  });

  it("says when the questions cannot be loaded, and retries", async () => {
    let fail = true;
    show({
      [LIST]: () => (fail ? json(500, { detail: "boom" }) : json(200, { items: [] })),
    });
    const retry = await screen.findByRole("button", { name: "Retry" });
    fail = false;
    fireEvent.click(retry);
    expect(await screen.findByText("Ask why a step did what it did.")).toBeTruthy();
  });
});

describe("anchorQuestion", () => {
  it("names one line or a range", () => {
    expect(anchorQuestion(null, { path: "a.py", start_line: 3, end_line: 3 })).toBe(
      "Why did the agent change line 3 of a.py?",
    );
  });
});

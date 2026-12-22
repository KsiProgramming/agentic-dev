import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { ResultOutput } from "./result-output";

const show = (text: string, data: unknown = null, schema?: unknown) =>
  render(<ResultOutput text={text} data={data} schema={schema} />);

// Radix tabs choose on mouse down.
const view = (name: "Rendered" | "JSON") =>
  fireEvent.mouseDown(screen.getByRole("tab", { name }), { button: 0 });

const rendered = () => screen.getByRole("tabpanel", { name: "Rendered" });

test("text is drawn as Markdown, and the JSON view says there was no JSON", () => {
  show("## Weather\n\n- **Rain** in Oslo\n- Sun\n\n![x](https://example.com/pixel.png)");

  expect(screen.getByRole("heading", { name: "Weather" })).toBeTruthy();
  expect(within(rendered()).getAllByRole("listitem")).toHaveLength(2);
  expect(rendered().textContent).not.toContain("**");
  expect(document.querySelector("img")).toBeNull();

  view("JSON");
  expect(screen.getByText(/The server sent no JSON/)).toBeTruthy();
  expect(screen.getByRole("tabpanel", { name: "JSON" }).textContent).toContain("**Rain**");
  view("Rendered");
});

test("a page of HTML is shown as the text it is, and so is a tag inside Markdown", () => {
  show("<html><body><script>alert(1)</script></body></html>");
  expect(rendered().textContent).toContain("<script>alert(1)</script>");
  expect(rendered().querySelector("script, body")).toBeNull();
});

test("a tag inside Markdown is not dropped", () => {
  show("Use List<String> here.\n\n<details>\n\nand **more**");
  expect(rendered().textContent).toContain("List<String>");
  expect(rendered().textContent).toContain("<details>");
  expect(rendered().querySelector("details")).toBeNull();
});

test("only a whole http(s) address is a link", () => {
  show("[go](javascript:alert(1))", {
    home: "https://example.com/a",
    trick: "javascript:alert(1)",
  });
  expect(screen.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual([
    "https://example.com/a",
  ]);
});

const SCHEMA = {
  type: "object",
  $defs: {
    Place: {
      type: "object",
      properties: {
        name: { type: "string", title: "Place name" },
        maxTemp: { type: "number", description: "In Celsius." },
      },
    },
  },
  properties: {
    places: { type: "array", items: { $ref: "#/$defs/Place" } },
    ok: { type: "boolean", title: "All fine", description: "Whether all went well." },
  },
};

test("data is fields and a table, labelled from its schema, with nothing nested in a cell", () => {
  const data = {
    places: [
      { name: "Zürich", maxTemp: 21.5, days: [{ d: "Mon" }, { d: "Tue" }] },
      { name: "東京 🌧", maxTemp: null, days: [] },
    ],
    ok: true,
  };
  show(JSON.stringify(data), data, SCHEMA);

  expect(screen.getByText("All fine")).toBeTruthy();
  expect(screen.getByText("Whether all went well.")).toBeTruthy();
  // The cards under `md` draw the same data again, so the outer table is the first one.
  const table = screen.getAllByRole("table")[0]!;
  expect(
    within(table)
      .getAllByRole("columnheader")
      .map((h) => h.textContent),
  ).toEqual(["Place name", "Max temp", "Days"]);
  expect(within(table).getByText("東京 🌧")).toBeTruthy();
  expect(table.textContent).not.toContain("{");
  // The text was only the data as JSON, so it is not repeated.
  expect(rendered().textContent).not.toContain('"places"');

  const tables = screen.getAllByRole("table").length;
  const open = within(table).getByRole("button", { name: "2 items" });
  fireEvent.click(open);
  expect(open.getAttribute("aria-expanded")).toBe("true");
  expect(within(table).getAllByText("Mon").length).toBeGreaterThan(0);
  expect(screen.getAllByRole("table")).toHaveLength(tables + 1);
});

test("text comes first, then the data", () => {
  show("Found **one**.", { count: 1 });
  const all = rendered().textContent ?? "";
  expect(all.indexOf("Found one.")).toBeGreaterThan(-1);
  expect(all.indexOf("Found one.")).toBeLessThan(all.indexOf("Count"));
});

test("a server's wrapped list is not shown twice", () => {
  show('["a","b"]', { result: ["a", "b"] });
  expect(screen.getAllByText("a")).toHaveLength(1);
});

test("JSON in a string is drawn, not shown as source", () => {
  show("", { payload: '{"city":"Oslo"}' });
  expect(screen.getByText("Oslo")).toBeTruthy();
  expect(rendered().textContent).not.toContain('{"city"');
});

test("data that breaks its schema is still drawn from what was received", () => {
  show("", { places: "none today", ok: "yes", extra: 3 }, SCHEMA);
  expect(screen.getByText("none today")).toBeTruthy();
  expect(screen.getByText("yes")).toBeTruthy();
  expect(screen.getByText("Extra")).toBeTruthy();
});

test("a long list shows 50 rows until asked for all", () => {
  show("", { rows: Array.from({ length: 60 }, (_, i) => ({ n: i })) });
  const table = screen.getByRole("table");
  expect(within(table).getAllByRole("row")).toHaveLength(51);
  fireEvent.click(screen.getByRole("button", { name: "Show all 60" }));
  expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(61);
});

test("past four levels a value is JSON", () => {
  show("", { a: { b: { c: { d: { e: { f: 1 } } } } } });
  expect(screen.getByRole("group", { name: "JSON" })).toBeTruthy();
});

test("names that are not the object's own are never read", () => {
  show("", JSON.parse('{"__proto__":"p","constructor":"c"}'), SCHEMA);
  expect(screen.getByText("p")).toBeTruthy();
  expect(screen.getByText("c")).toBeTruthy();
});

test("an empty answer says so", () => {
  show("", null);
  expect(screen.getByText("The server sent nothing back.")).toBeTruthy();
  expect(screen.queryByRole("tab")).toBeNull();
});

test("the answer can be copied, and the chosen view is kept for the next one", async () => {
  const writeText = vi.fn(() => Promise.resolve());
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const first = show("**hi**");
  fireEvent.click(screen.getByRole("button", { name: "Copy the answer" }));
  expect(writeText).toHaveBeenCalledWith("**hi**");
  view("JSON");
  first.unmount();

  show("again");
  expect(screen.getByRole("tab", { name: "JSON" }).getAttribute("aria-selected")).toBe("true");
  view("Rendered");
  vi.unstubAllGlobals();
});

test("names that are data are shown as they are", () => {
  const counts = { "src/my_file.py": 3, MAX_RETRIES: 5, iPhone: 1 };
  const schema = {
    type: "object",
    properties: { by_file: { type: "object", additionalProperties: { type: "integer" } } },
  };
  show("", { by_file: { ...counts, total_count: 9 }, loose: counts }, schema);

  for (const name of ["src/my_file.py", "MAX_RETRIES", "iPhone"]) {
    expect(screen.getAllByText(name)).toHaveLength(2);
  }
  expect(screen.getByText("total_count")).toBeTruthy();
});

test("JSON is never drawn inside a table", () => {
  show("", { a: [{ b: [{ c: [{ d: { e: 1 } }] }] }] });
  for (let open = screen.queryAllByRole("button"); open.length;) {
    const closed = open.filter((b) => b.getAttribute("aria-expanded") === "false");
    if (closed.length === 0) break;
    fireEvent.click(closed[0]!);
    open = screen.queryAllByRole("button");
  }
  expect(document.querySelector('td [data-slot="json-view"]')).toBeNull();
  expect(screen.getAllByRole("group", { name: "JSON" }).length).toBeGreaterThan(0);
});

test("one wrapped value is not shown twice, and Copy takes the text and the data", () => {
  const writeText = vi.fn(() => Promise.resolve());
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const first = show("hello", { result: "hello" });
  expect(screen.getAllByText("hello")).toHaveLength(1);
  first.unmount();

  show("Found one.", { count: 1 });
  fireEvent.click(screen.getByRole("button", { name: "Copy the answer" }));
  expect(writeText).toHaveBeenCalledWith('Found one.\n\n{\n  "count": 1\n}');
  vi.unstubAllGlobals();
});

test("a wrapped text is drawn as Markdown, once", () => {
  const text = "Pages:\n\n- **one**";
  show(text, { result: text });
  expect(within(rendered()).getByRole("listitem").textContent).toBe("one");
  expect(within(rendered()).queryByText("Result")).toBeNull();
});

test("a first block that repeats the data is left out, and a server's note after it stays", () => {
  const data = { results: [{ title: "Triggers", content: "# Triggers\n\nUse **one**." }] };
  show(`${JSON.stringify(data)}\nPass the session id next time.`, data);

  expect(rendered().textContent).toContain("Pass the session id next time.");
  expect(rendered().textContent).not.toContain('{"results"');
  // A document in a field is drawn too.
  expect(screen.getAllByRole("heading", { name: "Triggers" }).length).toBeGreaterThan(0);
  expect(rendered().textContent).not.toContain("**one**");
});

test("rows that hold a document are cards, never a table", () => {
  show("", { results: [{ title: "Triggers", content: "# Triggers\n\nUse one." }] });
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.getByRole("heading", { name: "Triggers" })).toBeTruthy();
});

test("source and YAML with comment lines stay as written", () => {
  const content = "# Deploy\nspec:\n  name: __main__\n";
  show("", { content });
  expect(rendered().textContent).toContain(content);
});

test("an empty wrapped value and a different first block are still shown", () => {
  const first = show("", { result: "" });
  expect(rendered().textContent).toContain("Result");
  first.unmount();

  show('{"b":2}\nnote', { a: 1 });
  expect(rendered().textContent).toContain('{"b":2}');
});

test("a page with no blank line under its title is still a document", () => {
  show("", { content: "# Triggers\nUse **one**.\n## Custom\nMore." });
  expect(screen.getByRole("heading", { name: "Triggers" })).toBeTruthy();
});

test("a failure's data that repeats its message is left to the JSON view", () => {
  const data = { error: { code: -32007, message: "Provide a variable.", data: { reason: "x" } } };
  render(<ResultOutput text="Error: Provide a variable." data={data} failed />);
  expect(screen.queryByTestId("data-view")).toBeNull();
  expect(screen.getByText(/Provide a variable/)).toBeTruthy();
});

test("a long field description is not repeated under the value", () => {
  const schema = {
    type: "object",
    properties: {
      a: { type: "string", description: "x".repeat(200) },
      b: { type: "string", description: "Short help." },
    },
  };
  render(<ResultOutput text="" data={{ a: "1", b: "2" }} schema={schema} />);
  expect(screen.queryByText("x".repeat(200))).toBeNull();
  expect(screen.getByText("Short help.")).toBeTruthy();
});

test("a failure's data with more than the error is still shown", () => {
  render(
    <ResultOutput text="Error: X" data={{ error: { message: "X" }, allowed: ["a"] }} failed />,
  );
  expect(screen.getByTestId("data-view")).toBeTruthy();
});

test("an answer that opens with a details block is drawn, not shown as markup", () => {
  render(
    <ResultOutput
      text={"<details>\n\n<summary>More</summary>\n\nbody\n\n</details>"}
      data={null}
    />,
  );
  expect(document.querySelector("details summary")?.textContent).toBe("More");
});

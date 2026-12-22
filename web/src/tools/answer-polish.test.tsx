import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { formatSize } from "@/runs/artifacts/artifacts";

import { ResultOutput } from "./result-output";

const LONG = "A comparison site for outdoor gear. ".repeat(10);
const SITES = {
  sites: [{ about: LONG, mcp: "https://example.com/a/very/long/path/mcp", name: "Bergzo" }],
};
const DAILY = { daily: [{ time: "2026-12-22", max: 9.2, min: 4.9 }] };

test("a row's long text is cut until asked for, and all of it is in the page", () => {
  render(<ResultOutput text="" data={SITES} />);
  const table = screen.getByRole("table");
  expect(table.textContent).toContain(LONG.trim());
  const more = screen.getAllByRole("button", { name: "Show more of About" })[0]!;
  expect(more.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(more);
  expect(
    screen.getByRole("button", { name: "Show less of About" }).getAttribute("aria-expanded"),
  ).toBe("true");
});

test("a record's name comes first and its long prose last, an address on one line", () => {
  render(<ResultOutput text="" data={SITES} />);
  const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
  expect(headers).toEqual(["Name", "Mcp", "About"]);
  const link = screen.getAllByRole("link")[0]!;
  expect(link.className).toContain("truncate");
  expect(link.textContent).toBe("https://example.com/a/very/long/path/mcp");
  expect(link.getAttribute("title")).toBe(link.textContent);
});

test("with a table, the data comes first and the server's text waits closed", () => {
  render(<ResultOutput text={"2026-12-22: max 9.2, min 4.9"} data={DAILY} />);
  const details = document.querySelector("details")!;
  expect(details.open).toBe(false);
  expect(details.querySelector("summary")!.textContent).toBe("The server's text");
  expect(details.textContent).toContain("2026-12-22: max 9.2, min 4.9");
  const table = screen.getByRole("table");
  expect(table.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("without a table, and after a failure, the text stays first", () => {
  const { unmount } = render(<ResultOutput text="Hello" data={{ answer: 1 }} />);
  expect(document.querySelector("details")).toBeNull();
  unmount();
  render(<ResultOutput text="It failed" data={DAILY} failed />);
  expect(document.querySelector("details")).toBeNull();
});

test("sizes in bytes are written out", () => {
  expect(formatSize(1)).toBe("1 byte");
  expect(formatSize(177)).toBe("177 bytes");
});

test.each([
  [
    "The answer is: do not use v1, it is removed. Details below.",
    { sources: [{ title: "Docs", url: "https://e.com" }] },
  ],
  ['{"items":[{"id":1}]}\nResults truncated: 200 more, pass page=2.', { items: [{ id: 1 }] }],
  ["Read this first.", { rows: [{ a: "one", b: "two", c: "three" }] }],
])("a text that says more than the table is not folded away (%#)", (text, data) => {
  render(<ResultOutput text={text} data={data} />);
  expect(document.querySelector("details")).toBeNull();
});

test("a record shows no field it does not have", () => {
  render(<ResultOutput text="" data={{ r: [{ constructor: "a" }, { name: "b" }] }} />);
  const cards = screen.getAllByRole("list").at(-1)!;
  expect(cards.querySelectorAll("li")[1]!.textContent).toBe("Nameb");
});

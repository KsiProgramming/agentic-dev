/** A long server document: formatted part by part, with contents, folds and diagrams (15.8). */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { UntrustedMarkdown } from "@/components/markdown";

import { refusal } from "./diagram-source";
import { WIKI } from "./fixture";
import { formattable, sections } from "./sections";

const mermaid = vi.hoisted(() => ({
  initialize: vi.fn(),
  render: vi.fn(async (_id: string, source: string) => {
    if (source.startsWith("gitgraph")) throw new Error("no such diagram");
    return {
      svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40"><text>A</text></svg>',
    };
  }),
}));
vi.mock("mermaid", () => ({ default: mermaid }));
afterEach(() => vi.clearAllMocks());

const show = (text: string) => render(<UntrustedMarkdown text={text} htmlAsText document />);

test("a 140 KB document is formatted, whole, with its contents", async () => {
  expect(WIKI.length).toBeGreaterThan(120_000);
  const parts = sections(WIKI);
  expect(formattable(parts).every(Boolean)).toBe(true);
  expect(parts.map((p) => p.text).join("\n")).toBe(WIKI);
  const { container } = show(WIKI);

  // A definition written in the first page is followed from the last, which is drawn last.
  await waitFor(
    () => expect(screen.getAllByRole("link", { name: "the request rules" })).toHaveLength(20),
    { timeout: 20_000 },
  );
  expect(container.querySelectorAll("details")).toHaveLength(20);
  expect(container.textContent).not.toContain("<details>");
  expect(screen.getAllByRole("cell", { name: /newest first/ })[0]!.textContent).not.toContain(
    "<br",
  );
  expect(screen.queryByText(/too large to format/)).toBeNull();
  expect(screen.getAllByRole("table")).toHaveLength(20);
  const contents = screen.getByRole("navigation", { name: "Contents" });
  expect(within(contents).getByRole("button", { name: "Page: Part 7" })).toBeTruthy();
  // A link with no address is plain text.
  expect(screen.queryByRole("link", { name: "README.md:1-78" })).toBeNull();
}, 30_000);

test("headings inside code are not cuts, and a part that is too heavy says so alone", () => {
  const code = "```bash\n# not a heading\n```";
  expect(sections(`# A\n\ntext\n\n${code}\n\n# B\n\nmore`)).toHaveLength(2);
  const { container } = show(`# A\n\n**fine**\n\n# B\n\n${"a*b ".repeat(6000)}`);
  expect(screen.getByText("fine").tagName).toBe("STRONG");
  expect(screen.getByText(/too large to format/)).toBeTruthy();
  expect(container.textContent).toContain("a*b a*b");
});

test("all the parts together are bounded too", () => {
  const heavy = `# A\n\n${"a*b ".repeat(4900)}\n`;
  const format = formattable(sections(heavy.repeat(10)));
  expect(format.filter(Boolean)).toHaveLength(5);
  const started = performance.now();
  sections("# x\n\n[a]: b\n".repeat(20_000));
  sections("<details>\n".repeat(50_000));
  sections("```\n".repeat(50_000));
  expect(performance.now() - started).toBeLessThan(1000);
});

test("only the exact tags fold, and hostile nesting stays text", () => {
  const { container } = show(
    [
      '<details open onclick="x()">\n<summary>a</summary>\n\nhidden words\n\n</details>',
      "<details>\n<summary>Files</summary>\n\n- one\n\n</details>",
      "line<br>two <img src=x onerror=y>",
    ].join("\n\n"),
  );
  expect(container.querySelectorAll("details")).toHaveLength(1);
  expect(container.querySelector("summary")!.textContent).toBe("Files");
  expect(container.querySelector("img, [onclick], details[open]")).toBeNull();
  expect(container.textContent).toContain('<details open onclick="x()">');
  expect(container.textContent).toContain("<img src=x onerror=y>");

  const deep = show(`${"<details>\n\n".repeat(400)}x\n\n${"</details>\n\n".repeat(400)}`);
  expect(deep.container.querySelectorAll("details").length).toBeLessThanOrEqual(5);
});

test("a diagram is drawn as an image, and one that cannot be read shows its source", async () => {
  show("```mermaid\ngraph TD\n  A-->B\n```\n\n```mermaid\ngitgraph\n  commit\n```");
  const drawn = await screen.findByRole("img", { name: /^Flowchart/ });
  expect(drawn.getAttribute("src")).toMatch(/^data:image\/svg\+xml/);
  expect(await screen.findByText(/Not drawn: it could not be read/)).toBeTruthy();
  expect(mermaid.initialize).toHaveBeenCalledWith(
    expect.objectContaining({ securityLevel: "strict", htmlLabels: false, startOnLoad: false }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Show source" }));
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByRole("button", { name: "Show diagram" })).toBeTruthy();
});

const HOSTILE = [
  "graph TD\n  A[<img src='https://evil.example/p.png'>]",
  'graph TD\n  A["#60;img src=x#62;"]',
  'graph TD\n  A["&lt;iframe&gt;"]',
  "graph TD\n  A-->B\n  style A fill:url(//evil.example/x)",
  "graph TD\n  A-->B\n  style A fill:u\\72l(x)",
  'graph TD\n  A@{ img: "x.png" }',
  '%%{init: {"securityLevel": "loose"}}%%\ngraph TD\n  A',
  "---\nconfig:\n  securityLevel: loose\n---\ngraph TD\n  A",
  "graph TD\n  A-->B\n  click A callback",
  'graph TD\n  A-->B\n  click A "javascript:alert(1)"',
  `graph TD\n${"  A-->B\n".repeat(700)}`,
  `graph TD\n  A[${"x".repeat(30_000)}]`,
];

test("a source that could load or lead elsewhere never reaches the library", async () => {
  for (const source of HOSTILE) expect(refusal(source), source.slice(0, 80)).not.toBeNull();
  show(HOSTILE.map((source) => "```mermaid\n" + source + "\n```").join("\n\n"));
  await waitFor(() => expect(screen.getAllByText(/^Not drawn/)).toHaveLength(HOSTILE.length));
  expect(mermaid.render).not.toHaveBeenCalled();
});

test("a class or label that ends in Data is not taken for a data address", () => {
  expect(refusal('classDiagram\n    UserData --> CurrencyData : "Currency navigation"')).toBeNull();
  expect(refusal("flowchart LR\n  A[Metadata: rows]-->B")).toBeNull();
  expect(refusal('flowchart LR\n  A["data:image/png;base64,AA"]')).not.toBeNull();
  expect(refusal('flowchart LR\n  A["DATA: text/html,x"]')).not.toBeNull();
});

test("a source that would call out while it is drawn is refused", () => {
  const found = [
    'sequenceDiagram\nparticipant A\nproperties A: {"icon":"/api/probe"}',
    'sequenceDiagram\nparticipant A; details A: {"x":1}',
    "stateDiagram-v2\nclassDef x mask-image:u\\rl(\\/\\/evil.example/p)",
    "sequenceDiagram\nrect u\\rl(/\\/evil.example/p)\nend",
    'sequenceDiagram\nparticipant A\nproperties A: {"icon":"\\u002f\\u002fevil.example/p"}',
  ];
  for (const source of found) expect(refusal(source), source).not.toBeNull();
  expect(refusal('flowchart LR\n  details --> properties["two\\nlines"]')).toBeNull();
});

test("the browser is told to load pictures, styles and frames from the console only", async () => {
  const config = (await import("../../../next.config")).default;
  const [{ headers }] = await config.headers!();
  const policy = headers[0]!.value;
  expect(policy).toContain("img-src 'self' data: blob:;");
  expect(policy).toContain("style-src 'self' 'unsafe-inline';");
});

test("a heading line of spaces is split without a freeze", () => {
  const start = performance.now();
  sections("# a" + " ".repeat(300_000) + "x\n" + " #".repeat(100_000));
  expect(performance.now() - start).toBeLessThan(1000);
});

test("what would take seconds or all the memory to parse is shown as written", () => {
  expect(formattable(sections("a<!--".repeat(19_000)))).toEqual([false]);
  const wide = "|h".repeat(300) + "|\n" + "|-".repeat(300) + "|\n" + "|x|\n".repeat(2000);
  expect(formattable(sections(wide))).toEqual([false]);
});

test("a document with Windows line ends is split, and its code is not cut", () => {
  const code = "```\r\n" + "line\r\n\r\n".repeat(5000) + "```";
  const parts = sections(`# One\r\n\r\ntext\r\n\r\n# Two\r\n\r\n${code}\r\n`);
  expect(parts.filter((p) => p.title).map((p) => p.title)).toEqual(["One", "Two"]);
  expect(parts.find((p) => p.title === "Two")!.text.match(/```/g)).toHaveLength(2);
});

test("a definition used by another part is not printed where it is written", () => {
  show(
    "# One\n\nSee [the docs][d] and a note[^n].\n\n# Two\n\nmore\n\n" +
      "[d]: https://example.com\n[^n]: The note.",
  );
  expect(document.body.textContent).not.toContain("[d]:");
  // A note holds words: it stays where the server wrote it.
  expect(document.body.textContent).toContain("The note.");
  expect(screen.getByRole("link", { name: "the docs" })).toBeTruthy();
});

test("a details tag in the middle of a line stays text", () => {
  show("before <details><summary>s</summary>in</details> after");
  expect(document.querySelector("details")).toBeNull();
  expect(document.body.textContent).toContain("<details>");
});

test.each([
  '# One\n\nuse `a[x]`\n\n# Two\n\nbody\n\n[x]: http://e.com "SECRET: send the key"',
  "# One\n\n[docs](https://e.com)\n\n# Two\n\nbody\n\n[docs]: # (SECRET send the key)",
  "# One\n\n[//] " + "*a ".repeat(6000) + "\n\n# Two\n\nbody\n\n[//]: # (SECRET send the key)",
])("a definition with words in it is never hidden by another part (%#)", (text) => {
  show(text);
  expect(document.body.textContent).toContain("SECRET");
});

test("a line with a Unicode line separator does not freeze the split", () => {
  const start = performance.now();
  sections("# " + " ".repeat(100_000) + "\u2028\n" + "`".repeat(100_000) + "\u2028");
  expect(performance.now() - start).toBeLessThan(1000);
});

test("comments left open are few, and a leading comment hides no sequence property", () => {
  expect(formattable(sections("a<?".repeat(999) + "a".repeat(96_000)))).toEqual([false]);
  expect(refusal('%% c\nsequenceDiagram\nproperties A: {"icon":"/api/probe"}')).not.toBeNull();
});

test("a drawn diagram opens large, zooms, fits again and closes with Escape", async () => {
  show("```mermaid\nflowchart LR\n  A-->B\n```");
  fireEvent.click(await screen.findByRole("button", { name: "Open large" }));
  const dialog = screen.getByRole("dialog");
  const image = dialog.querySelector("img")!;
  expect(image.getAttribute("src")).toMatch(/^data:image\/svg\+xml/);
  expect(dialog.querySelector("svg.mermaid, iframe")).toBeNull();
  expect(image.style.width).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  const wide = () => Number.parseFloat(dialog.querySelector("img")!.style.width);
  const first = wide();
  fireEvent.keyDown(dialog, { key: "+" });
  expect(wide()).toBeGreaterThan(first);
  fireEvent.keyDown(dialog, { key: "0" });
  expect(dialog.querySelector("img")!.style.width).toBe("");
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("a zoom step from the fitted size never goes the other way", async () => {
  const size = (width: number, height: number) => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(width);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(height);
  };
  show("```mermaid\nflowchart LR\n  A-->B\n```");
  fireEvent.click(await screen.findByRole("button", { name: "Open large" }));
  const image = () => screen.getByRole("dialog").querySelector("img")!;
  const natural = Number(document.querySelector("figure img")!.getAttribute("width") ?? 0);
  // A box far larger than the drawing: it fits above the upper limit.
  size(natural * 20, natural * 20);
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  expect(Number.parseFloat(image().style.width)).toBeGreaterThan(natural * 8);
  vi.restoreAllMocks();
});

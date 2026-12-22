/** How another system's Markdown tree is changed before it is drawn (15.8). */

export interface MdNode {
  type: string;
  value?: string;
  identifier?: string;
  url?: string;
  title?: string | null;
  data?: { hName: string };
  position?: { start: { offset?: number }; end: { offset?: number } };
  children?: MdNode[];
}

/** Elements that hold blocks: text in them needs a paragraph of its own. */
const BLOCKS = ["root", "blockquote", "listItem", "footnoteDefinition", "details"];

/** Only these exact tags: no attribute is read from the source. */
const OPEN = /^<details(?:[ \t]+open)?>(?:\s*<summary>([^<]{0,300})<\/summary>)?$/i;
const SUMMARY = /^<summary>([^<]{0,300})<\/summary>$/i;
const CLOSE = /^<\/details>$/i;
const BREAK = /^<br[ \t]*\/?>$/i;
/** Deeper than this, a `<details>` stays the text it is. */
const MAX_NESTED = 5;

const element = (name: string, children: MdNode[]): MdNode => ({
  type: name,
  data: { hName: name },
  children,
});

const summary = (text: string): MdNode => element("summary", [{ type: "text", value: text }]);

/** A list of siblings with each matching `<details>` … `</details>` made one element. */
function folded(children: MdNode[], room: number): MdNode[] {
  const out: MdNode[] = [];
  const open: { at: number; node: MdNode; title: string | undefined }[] = [];
  let skipped = 0;
  for (const child of children) {
    const tag = child.type === "html" ? (child.value ?? "").trim() : null;
    const opening = tag === null ? null : OPEN.exec(tag);
    if (opening) {
      if (open.length >= room) skipped += 1;
      else open.push({ at: out.length, node: child, title: opening[1] });
      out.push(child);
      continue;
    }
    if (tag !== null && CLOSE.test(tag)) {
      const frame = skipped > 0 ? (skipped--, undefined) : open.pop();
      if (frame) {
        const inner = out.splice(frame.at).slice(1);
        const own = inner[0]?.type === "html" ? SUMMARY.exec(inner[0].value?.trim() ?? "") : null;
        if (own) inner.shift();
        const title = frame.title ?? own?.[1] ?? "Details";
        out.push(element("details", [summary(title), ...inner]));
        continue;
      }
    }
    out.push(child);
  }
  return out;
}

/** `<details>`, `<summary>` and `<br>` drawn as our own elements; all other HTML is left. */
export function knownHtml() {
  const walk = (node: MdNode, inside = 0) => {
    if (!node.children) return;
    // Only between blocks: in the middle of a line there is no room for a block.
    const siblings = BLOCKS.includes(node.type)
      ? folded(node.children, MAX_NESTED - inside)
      : node.children;
    node.children = siblings.map((child) => {
      if (child.type === "html" && BREAK.test(child.value?.trim() ?? "")) {
        const line: MdNode = { type: "break" };
        return BLOCKS.includes(node.type) ? { type: "paragraph", children: [line] } : line;
      }
      walk(child, inside + (child.type === "details" ? 1 : 0));
      return child;
    });
  };
  return (tree: MdNode) => walk(tree);
}

/** What Markdown would leave out of the page: raw HTML, an image and its words, and a link or
 * footnote definition nothing points to (`[//]: # (...)`, `[INFO]: done`). Definitions past
 * `own` characters were borrowed from another part, and are dropped when unused. */
export function hiddenAsText({ own, lent = [] }: { own: number; lent?: string[] }) {
  const elsewhere = new Set(lent);
  return (tree: MdNode, file: { value: unknown }) => {
    const source = String(file.value);
    const used = new Set<string>();
    const collect = (node: MdNode) => {
      if (node.type === "linkReference" || node.type === "footnoteReference") {
        used.add(`${node.type === "linkReference" ? "link" : "note"}:${node.identifier}`);
      }
      node.children?.forEach(collect);
    };
    collect(tree);

    // Another part may link with it, or only seem to (a `[x]` in code): it is left out here only
    // when it holds nothing but an address, so that no words of the server's are ever hidden.
    const onlyAnAddress = (node: MdNode) =>
      node.type === "definition" &&
      elsewhere.has(node.identifier ?? "") &&
      !node.title &&
      /^https?:\/\/\S+$/i.test(node.url ?? "");

    const written = (node: MdNode) =>
      source.slice(node.position?.start.offset ?? 0, node.position?.end.offset ?? 0);
    const unused = (node: MdNode) =>
      (node.type === "definition" && !used.has(`link:${node.identifier}`)) ||
      (node.type === "footnoteDefinition" && !used.has(`note:${node.identifier}`));

    const walk = (node: MdNode) => {
      node.children = node.children
        ?.filter(
          (child) =>
            !(
              unused(child) &&
              (onlyAnAddress(child) || (child.position?.start.offset ?? 0) >= own)
            ),
        )
        .map((child) => {
          const hidden = ["html", "image", "imageReference"].includes(child.type);
          if (!hidden && !unused(child)) {
            walk(child);
            return child;
          }
          const text: MdNode = {
            type: "text",
            value: child.type === "html" ? child.value : written(child),
          };
          return BLOCKS.includes(node.type) ? { type: "paragraph", children: [text] } : text;
        });
    };
    walk(tree);
  };
}

/**
 * What may be handed to the diagram library (15.8). The source is another system's: anything that
 * could load or lead somewhere else while it is measured is refused and shown as code.
 */

export const MAX_DIAGRAM = 20_000;
export const MAX_EDGES = 300;
const MAX_LINES = 400;

/** `&lt;img`, `#60;img`, `&#x3c;img`: the library turns these back into characters. */
const decoded = (source: string) =>
  source.replace(/(?:&|#)(?:lt;|#?x3c;|#?60;)/gi, "<").replace(/&#(\d{1,7});/g, (_, code) => {
    const point = Number(code);
    return point < 0x110000 ? String.fromCodePoint(point) : "";
  });

const OUTSIDE: [RegExp, string][] = [
  [/(?:https?:|ftp:|file:|wss?:)\s*\/|\/\/[a-z0-9-]+\.[a-z0-9]/i, "an address"],
  // A data address, not a class or a label that ends in "Data :".
  [/\b(?:javascript|vbscript)\s*:|\bdata:\s*(?:[a-z]+\/[a-z0-9+.-]+|[,;])/i, "an address"],
  [
    /<(?:\s*\/)?\s*(?:img|image|iframe|frame|link|style|script|object|embed|video|audio|source|svg|a|use|foreignobject|input|form|meta|base)\b/i,
    "HTML",
  ],
  // Any escape but `\n`: `u\rl(` is `url(` to a style sheet, `\/\/` an address to JSON.
  [/url\s*\(|@import|image-set\s*\(|\\(?!n)/i, "a style that loads"],
  [/@\{/, "a shape with attributes"],
  [/%%\{|^\s*---/, "its own settings"],
  [/^\s*(?:click|href|link|links)\s/im, "a link"],
];

/** Why the source is not drawn, or null. */
export function refusal(source: string): string | null {
  if (source.length > MAX_DIAGRAM || source.split("\n").length > MAX_LINES)
    return "it is too large";
  if ((source.match(/--|==|-\.|~~~/g)?.length ?? 0) > 2 * MAX_EDGES) return "it is too large";
  const text = decoded(source);
  // A sequence diagram's `properties` and `details` name an icon or a page to load.
  // Anywhere at a line's start: comments may come first.
  if (/^\s*sequenceDiagram/m.test(text) && /(?:^|;)\s*(?:properties|details)\s/im.test(text))
    return "it holds a link";
  const found = OUTSIDE.find(([pattern]) => pattern.test(text));
  return found ? `it holds ${found[1]}` : null;
}

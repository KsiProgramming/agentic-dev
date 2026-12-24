/** A team prompt's text and its `{{argument}}` slots, with the server's caps
 * (`agentic_runtime.prompts`), so that a form says what would be refused. */

export const PROMPT_ID_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/;
export const PROMPT_TEXT_CAP = 32_000;
export const PROMPT_DESCRIPTION_MAX = 1_024;
export const SAMPLE_MAX = 4_000;

export const slotOf = (name: string) => `{{${name}}}`;

/** How often the text holds the argument's slot. */
export const slotCount = (text: string, name: string) => text.split(slotOf(name)).length - 1;

/** `text` cut into its plain parts and the slots of the declared arguments. Any other
 * `{{…}}` is ordinary text, as the engine reads it. */
export function splitSlots(
  text: string,
  names: readonly string[],
): { text: string; slot: string | null }[] {
  const parts: { text: string; slot: string | null }[] = [];
  let rest = 0;
  for (const match of text.matchAll(/\{\{([A-Za-z_][A-Za-z0-9_.-]{0,63})\}\}/g)) {
    const name = match[1]!;
    if (!names.includes(name)) continue;
    if (match.index > rest) parts.push({ text: text.slice(rest, match.index), slot: null });
    parts.push({ text: match[0], slot: name });
    rest = match.index + match[0].length;
  }
  if (rest < text.length) parts.push({ text: text.slice(rest), slot: null });
  return parts;
}

/** An id to start from: the server's name for the prompt, in the letters an id may hold. */
export function suggestedId(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+/, "")
    .slice(0, 64)
    .replace(/-+$/, "");
}

/** The arguments as lines, for showing and comparing. */
export function argumentLines(
  args: readonly { name: string; description?: string | null; required?: boolean }[],
): string {
  return args
    .map((a) => {
      const about = a.description ? `: ${a.description}` : "";
      return `${a.name} (${a.required ? "required" : "optional"})${about}`;
    })
    .join("\n");
}

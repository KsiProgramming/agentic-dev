import { outline } from "@/architect/goal-file";

/** The titles of a file's numbered sections (`§2.1`), as the platform numbers them. */
export function sectionTitles(text: string, name: string): Record<string, string> {
  return Object.fromEntries(outline(text, name).map((s) => [s.id, s.title]));
}

/** `§2.1 Goals`, or the id alone when the outline has no such section. */
export function sectionName(id: string, titles: Record<string, string>): string {
  return Object.hasOwn(titles, id) && titles[id] ? `${id} ${titles[id]}` : id;
}

/**
 * Writes a `SKILL.md` from the edit form's fields (15.6). The name and the description are
 * written as JSON strings, which are valid YAML double-quoted scalars, so quotes, colons, `#`
 * and accents arrive unchanged and a name such as `123` stays text. The characters YAML would
 * fold or refuse inside quotes are escaped too.
 */
const YAML_UNSAFE = /[\u007f-\u009f\u2028\u2029\ufeff\ufffe\uffff]/g;

function quoted(text: string): string {
  return JSON.stringify(text).replace(
    YAML_UNSAFE,
    (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
}

export function composeSkillMd({
  name,
  description,
  body,
}: {
  name: string;
  description: string;
  body: string;
}): string {
  return `---\nname: ${quoted(name)}\ndescription: ${quoted(description)}\n---\n\n${body}\n`;
}

import { expect, test } from "vitest";

import { readSkillFiles } from "./read-files";

function file(path: string, content: string | Uint8Array): File {
  const made = new File([content as BlobPart], path.split("/").at(-1)!);
  Object.defineProperty(made, "webkitRelativePath", { value: path });
  return made;
}

test("the folder's name is stripped and relative paths are kept, in order", async () => {
  const bundle = await readSkillFiles([
    file("brief/scripts/check.sh", "echo"),
    file("brief/SKILL.md", "---\nname: brief\n---\nbody"),
    file("brief/references/template.md", "# T"),
  ]);

  expect(bundle.problem).toBeNull();
  expect(bundle.skillMd?.content).toContain("name: brief");
  expect(bundle.files.map((f) => [f.path, f.content, f.size])).toEqual([
    ["references/template.md", "# T", 3],
    ["scripts/check.sh", "echo", 4],
  ]);
});

test("one picked SKILL.md is the skill", async () => {
  const bundle = await readSkillFiles([new File(["body"], "SKILL.md")]);
  expect(bundle.skillMd?.content).toBe("body");
  expect(bundle.files).toEqual([]);
});

test("no SKILL.md at the top, or two, is refused with why", async () => {
  const none = await readSkillFiles([file("brief/sub/SKILL.md", "x")]);
  expect(none.problem).toBe("The folder has no SKILL.md at its top level.");
  expect((await readSkillFiles([new File(["x"], "notes.md")])).problem).toContain("SKILL.md");

  const two = await readSkillFiles([file("b/SKILL.md", "x"), file("b/skill.md", "y")]);
  expect(two.problem).toContain("two SKILL.md");
});

test("a file that is not UTF-8 is refused, never altered", async () => {
  const bundle = await readSkillFiles([
    file("b/SKILL.md", "x"),
    file("b/logo.png", new Uint8Array([0x89, 0x50, 0xff, 0xfe])),
    file("b/nul.txt", "a\u0000b"),
  ]);

  expect(bundle.files).toEqual([]);
  expect(bundle.refused).toEqual([
    { path: "logo.png", reason: "Not UTF-8 text" },
    { path: "nul.txt", reason: "Not UTF-8 text" },
  ]);
});

test("a byte-order mark is kept as the file has it", async () => {
  const bundle = await readSkillFiles([file("b/SKILL.md", "x"), file("b/a.txt", "\ufeffhi")]);
  expect(bundle.files[0]?.content).toBe("\ufeffhi");
});

test(".git and .DS_Store are left out and named", async () => {
  const bundle = await readSkillFiles([
    file("b/SKILL.md", "x"),
    file("b/.git/config", "secret"),
    file("b/refs/.DS_Store", "x"),
    file("b/.gitignore", "node_modules"),
  ]);

  expect(bundle.leftOut).toEqual([".git/config", "refs/.DS_Store"]);
  expect(bundle.files.map((f) => f.path)).toEqual([".gitignore"]);
});

test("the caps are applied before a file's content is read", async () => {
  const big = file("b/big.txt", "x".repeat(256 * 1024 + 1));
  big.arrayBuffer = () => Promise.reject(new Error("read"));
  const bundle = await readSkillFiles([file("b/SKILL.md", "x"), big]);
  expect(bundle.refused).toEqual([{ path: "big.txt", reason: "Larger than 256 KB" }]);

  const many = [file("b/SKILL.md", "x")];
  for (let i = 0; i < 51; i++) many.push(file(`b/f${i}.txt`, "x"));
  expect((await readSkillFiles(many)).problem).toContain("at most 50 files");

  const heavy = [file("b/SKILL.md", "x")];
  for (let i = 0; i < 9; i++) heavy.push(file(`b/h${i}.txt`, "x".repeat(256 * 1024)));
  expect((await readSkillFiles(heavy)).refused.map((r) => r.reason)).toEqual([
    "The files are larger than 2048 KB",
  ]);
});

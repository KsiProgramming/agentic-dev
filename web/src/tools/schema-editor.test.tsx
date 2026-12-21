import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, test } from "vitest";

import { editorFor, SchemaEditor, schemaOf, type EditorState } from "./schema-editor";
import { PATH_SCHEMA } from "./tool-fixtures";

function Harness({ initial, spy }: { initial: EditorState; spy?: (s: EditorState) => void }) {
  const [state, setState] = useState(initial);
  spy?.(state);
  return <SchemaEditor label="Input schema" state={state} onChange={setState} showProblems />;
}

test("a schema the builder can edit opens as fields, and its JSON round-trips", () => {
  const state = editorFor(PATH_SCHEMA);
  expect(state.mode).toBe("builder");
  expect(schemaOf(state)).toEqual({ schema: PATH_SCHEMA });

  render(<Harness initial={state} />);
  expect((screen.getByLabelText("Field 1 name") as HTMLInputElement).value).toBe("path");

  fireEvent.click(screen.getByRole("button", { name: "Edit as JSON" }));
  const text = screen.getByLabelText("Input schema as JSON") as HTMLTextAreaElement;
  expect(JSON.parse(text.value)).toEqual(PATH_SCHEMA);

  fireEvent.change(text, {
    target: {
      value: JSON.stringify({
        type: "object",
        properties: { path: { type: "string" }, depth: { type: "integer" } },
        additionalProperties: false,
      }),
    },
  });
  fireEvent.click(screen.getByRole("button", { name: "Use the field builder" }));
  expect((screen.getByLabelText("Field 2 name") as HTMLInputElement).value).toBe("depth");
  expect((screen.getByLabelText("Field 2 type") as HTMLSelectElement).value).toBe("integer");
});

test("a schema the builder cannot edit opens as JSON with the reason, and stays there", () => {
  const schema = { type: "object", properties: { a: { $ref: "#/$defs/a" } }, $defs: { a: {} } };
  const state = editorFor(schema);
  expect(state.mode).toBe("json");

  render(<Harness initial={state} />);
  expect(screen.getByText(/field builder cannot edit this schema/i)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Use the field builder" }));
  expect(screen.getByLabelText("Input schema as JSON")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toMatch(/cannot edit this schema/);
});

test("JSON that does not parse, or is not an object, is an error and cannot go back", () => {
  expect(schemaOf({ mode: "json", text: "{", reason: null })).toEqual({
    error: "This is not valid JSON.",
  });
  expect(schemaOf({ mode: "json", text: "[]", reason: null })).toEqual({
    error: "The root of the schema must be a JSON object.",
  });
  expect(schemaOf({ mode: "json", text: '"x"', reason: null })).toHaveProperty("error");

  render(<Harness initial={{ mode: "json", text: "{", reason: null }} />);
  fireEvent.click(screen.getByRole("button", { name: "Use the field builder" }));
  expect(screen.getByRole("status").textContent).toMatch(/not valid JSON/);
});

test("a schema over the size cap is refused", () => {
  const big = { type: "object", properties: {}, description: "x".repeat(17 * 1024) };
  expect(schemaOf({ mode: "json", text: JSON.stringify(big), reason: null })).toEqual({
    error: "The schema is larger than 16 KB.",
  });
});

test("a choice field has an options editor, and fields can be added and removed", () => {
  render(<Harness initial={{ mode: "builder", fields: [] }} />);
  expect(screen.getByText(/takes no arguments/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Add field" }));
  fireEvent.change(screen.getByLabelText("Field 1 name"), { target: { value: "env" } });
  fireEvent.change(screen.getByLabelText("Field 1 type"), { target: { value: "choice" } });
  fireEvent.change(screen.getByLabelText("Field 1 option 1"), { target: { value: "prod" } });
  fireEvent.click(screen.getByRole("button", { name: "Add option" }));
  fireEvent.change(screen.getByLabelText("Field 1 option 2"), { target: { value: "prod" } });
  expect(screen.getByText("Each option can appear only once.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove option 2 of field 1" }));
  expect(screen.queryByText("Each option can appear only once.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Remove field 1" }));
  expect(screen.queryByLabelText("Field 1 name")).toBeNull();
});

import { expect, test } from "vitest";

import { ApiError } from "@/api/errors";

import { FIELD_OF_CODE, refusalOf } from "./definition-errors";

const refused = (status: number, code: string, message = "words") =>
  new ApiError(status, { detail: { code, message } }, "fallback");

test.each([
  ["path_invalid", "path"],
  ["input_schema_invalid", "input_schema"],
  ["output_schema_invalid", "output_schema"],
  ["remote_tool_invalid", "remote_tool"],
  ["remote_tool_not_listed", "remote_tool"],
  ["writes_need_sends_out", "writes"],
  ["connection_mismatch", "connection"],
  ["connection_id_invalid", "connection"],
  ["definition_incomplete", "description"],
  ["tool_exists", "id"],
  ["tool_id_invalid", "id"],
  ["timeout_invalid", "timeout"],
  ["address_refused", "remote_tool"],
  ["connect_failed", "remote_tool"],
  ["timeout", "remote_tool"],
  ["tls_error", "remote_tool"],
])("the server's %s lands on %s", (code, field) => {
  expect(refusalOf(refused(422, code)).field).toBe(field);
  expect(FIELD_OF_CODE[code]).toBe(field);
});

test("an unknown code, and an error that is not a refusal, land on the form", () => {
  expect(refusalOf(refused(422, "something_new", "Odd."))).toEqual({
    field: "form",
    code: "something_new",
    message: "Odd.",
  });
  expect(refusalOf(new Error("Could not reach the API."))).toMatchObject({
    field: "form",
    code: null,
    message: "Could not reach the API.",
  });
});

test("a failed listing is said in words with its code", () => {
  expect(refusalOf(refused(422, "address_refused")).message).toContain("address_refused");
});

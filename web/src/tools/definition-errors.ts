import { ApiError } from "@/api/errors";

/** The parts of the definition form a refusal can land on. `form` is the form as a whole. */
export type FormField =
  | "id"
  | "connection"
  | "path"
  | "remote_tool"
  | "description"
  | "timeout"
  | "writes"
  | "input_schema"
  | "output_schema"
  | "form";

/** Where the server's fixed refusal codes show (`agentic_store.custom_tools`,
 * `agentic_api.custom_tools.routes`). A code that is not here shows on the form. */
export const FIELD_OF_CODE: Readonly<Record<string, FormField>> = {
  tool_exists: "id",
  tool_id_invalid: "id",
  connection_id_invalid: "connection",
  connection_mismatch: "connection",
  path_invalid: "path",
  remote_tool_invalid: "remote_tool",
  remote_tool_not_listed: "remote_tool",
  // Asking an MCP server for the tool failed: the call's own fixed codes.
  address_refused: "remote_tool",
  connect_failed: "remote_tool",
  timeout: "remote_tool",
  tls_error: "remote_tool",
  redirect_refused: "remote_tool",
  response_too_large: "remote_tool",
  connection_not_usable: "remote_tool",
  not_mcp: "remote_tool",
  definition_incomplete: "description",
  timeout_invalid: "timeout",
  writes_need_sends_out: "writes",
  input_schema_invalid: "input_schema",
  output_schema_invalid: "output_schema",
};

/** What a person reads for a fixed code of a call to an MCP server. */
const CALL_TEXT: Readonly<Record<string, string>> = {
  address_refused: "The server's address is not allowed from here (address_refused).",
  connect_failed: "The server could not be reached (connect_failed).",
  timeout: "The server did not answer in time (timeout).",
  tls_error: "The TLS handshake with the server failed (tls_error).",
  redirect_refused:
    "The server answered with a redirect, which is never followed (redirect_refused).",
  response_too_large: "The server's answer is too large (response_too_large).",
  connection_not_usable: "The connection needs a secret and has none (connection_not_usable).",
};

export interface Refusal {
  field: FormField;
  code: string | null;
  message: string;
}

/** A refused request (or any error) as the field it names and the words to show there. */
export function refusalOf(err: unknown): Refusal {
  const code = err instanceof ApiError ? err.code : null;
  const message = err instanceof Error ? err.message : String(err);
  const field = (code !== null ? FIELD_OF_CODE[code] : undefined) ?? "form";
  return { field, code, message: (code !== null ? CALL_TEXT[code] : undefined) ?? message };
}

/** The words for a failed listing of an MCP server's tools (`GET .../remote-tools`). */
export function listingProblem(err: unknown): string {
  return refusalOf(err).message;
}

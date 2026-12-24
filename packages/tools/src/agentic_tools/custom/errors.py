"""The one exception of a guarded call: a fixed code and a short fixed message."""

from agentic_runtime.custom_tools import (
    ADDRESS_REFUSED,
    CLIENT_REQUEST_REFUSED,
    CONNECT_FAILED,
    CONNECTION_NOT_USABLE,
    INPUT_INVALID,
    OUTPUT_INVALID,
    REDIRECT_REFUSED,
    REMOTE_TOOL_NOT_LISTED,
    REQUEST_TOO_LARGE,
    RESPONSE_TOO_LARGE,
    TIMEOUT,
    TLS_ERROR,
    TOOL_CHANGED,
    UNKNOWN_TOOL,
)

MCP_ERROR: str = "mcp_error"
"""The code of a server's own error: an MCP result that says `isError`, or a JSON-RPC error."""

MESSAGES: dict[str, str] = {
    MCP_ERROR: "the server answered with an error",
    INPUT_INVALID: "the arguments do not match the tool's input schema; nothing was sent",
    OUTPUT_INVALID: "the answer does not match the tool's output schema",
    TIMEOUT: "the endpoint did not answer in time",
    REDIRECT_REFUSED: "the endpoint answered with a redirect, which is never followed",
    ADDRESS_REFUSED: "the endpoint's address is not allowed",
    TLS_ERROR: "the TLS handshake with the endpoint failed",
    RESPONSE_TOO_LARGE: "the answer is larger than 1 MB",
    REQUEST_TOO_LARGE: "the request is larger than 256 KB",
    TOOL_CHANGED: "the server no longer lists this tool with the published input schema",
    CONNECTION_NOT_USABLE: "the tool's connection needs a secret and has none",
    CONNECT_FAILED: "the endpoint could not be reached",
    UNKNOWN_TOOL: "no such tool is pinned to this run",
    REMOTE_TOOL_NOT_LISTED: "the server does not list this tool",
    CLIENT_REQUEST_REFUSED: (
        "the server asked for something the platform does not give a server "
        "(sampling, roots or elicitation)"
    ),
}


class CallError(Exception):
    """A call failed with one of the fixed codes. `detail` is extra text already safe to show
    (a redacted 4xx body excerpt); it is never the remote's own unredacted words."""

    def __init__(
        self,
        code: str,
        detail: str | None = None,
        *,
        status: int | None = None,
        bytes_in: int = 0,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.status = status
        """The HTTP status the endpoint answered, when it did."""
        self.bytes_in = bytes_in

    def text(self) -> str:
        if self.code.startswith("http_"):
            message = f"the endpoint answered with status {self.code.removeprefix('http_')}"
        else:
            message = MESSAGES.get(self.code, "the call failed")
        text = f"{self.code}: {message}"
        return f"{text}\n{self.detail}" if self.detail else text

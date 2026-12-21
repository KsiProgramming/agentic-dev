"""An HTTP user tool call: `POST <base_url><path>` with the arguments as a JSON body."""

import asyncio
import json
from dataclasses import dataclass
from typing import cast

from pydantic import JsonValue, SecretStr

from agentic_runtime.custom_tools import (
    ERROR_BODY_CAP,
    HEADER_IDEMPOTENCY,
    HEADER_NODE,
    HEADER_RUN,
    HEADER_TOOL,
    REQUEST_CAP,
    REQUEST_TOO_LARGE,
    RESPONSE_CAP,
    RESPONSE_TOO_LARGE,
    TIMEOUT,
    CustomToolVersionData,
    ToolEndpoint,
    http_error_code,
    idempotency_key,
)
from agentic_secrets.redact import redact

from .errors import CallError
from .net import GuardPolicy, classify, guarded_client


@dataclass(frozen=True)
class RawAnswer:
    """What an endpoint answered, before redaction: the body as text and, for a JSON body, the
    parsed value."""

    status: int | None
    text: str
    data: JsonValue = None
    is_json: bool = False
    is_error: bool = False
    bytes_out: int = 0
    bytes_in: int = 0


def join_url(base_url: str, path: str) -> str:
    """`<base_url><path>`, with exactly one slash between them."""
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def credential_headers(endpoint: ToolEndpoint, secret: SecretStr | None) -> dict[str, str]:
    """The header that carries the connection's credential; none for `auth: none`."""
    if endpoint.auth == "none" or secret is None:
        return {}
    value = secret.get_secret_value()
    if endpoint.auth == "bearer":
        return {"Authorization": f"Bearer {value}"}
    return {endpoint.header_name or "Authorization": value}


def version_url(version: CustomToolVersionData) -> str:
    """The URL a call of `version` goes to: `base_url` plus the path (HTTP), `base_url` (MCP)."""
    if version.endpoint.kind == "http":
        return join_url(version.endpoint.base_url, version.path or "")
    return version.endpoint.base_url


async def call_http(
    version: CustomToolVersionData,
    secret: SecretStr | None,
    arguments: dict[str, JsonValue],
    policy: GuardPolicy,
    *,
    run_id: str,
    node_id: str | None,
) -> RawAnswer:
    """One call. Raises `CallError` with a fixed code when the call fails before an answer (or
    answers a 4xx or 5xx, whose code is `http_<status>`)."""
    body = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
    if len(body) > REQUEST_CAP:
        raise CallError(REQUEST_TOO_LARGE)
    headers = {
        **credential_headers(version.endpoint, secret),
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain;q=0.5",
        "Accept-Encoding": "identity",
        HEADER_RUN: run_id,
        HEADER_TOOL: version.ref,
    }
    if node_id:  # a test call has no node
        headers[HEADER_NODE] = node_id
    if version.writes:
        headers[HEADER_IDEMPOTENCY] = idempotency_key(run_id, node_id or "", arguments)
    client, transport = guarded_client(policy, timeout_s=version.timeout_s, headers=headers)
    try:
        async with asyncio.timeout(version.timeout_s):
            async with (
                client,
                client.stream("POST", version_url(version), content=body) as response,
            ):
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > RESPONSE_CAP:
                    raise CallError(RESPONSE_TOO_LARGE)
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > RESPONSE_CAP:
                        raise CallError(RESPONSE_TOO_LARGE)
                    chunks.append(chunk)
                status = response.status_code
                content_type = response.headers.get("content-type", "").lower()
    except CallError:
        raise
    except TimeoutError as e:
        raise CallError(TIMEOUT) from e
    except Exception as e:
        raise classify(e, transport) from e
    raw = b"".join(chunks)
    text = raw.decode("utf-8", errors="replace")
    if 400 <= status < 500:
        excerpt = redact(text)[:ERROR_BODY_CAP] or None
        raise CallError(http_error_code(status), excerpt, status=status, bytes_in=len(raw))
    if status >= 300:  # 3xx never gets here (the transport refuses it); 5xx is the code only
        raise CallError(http_error_code(status), status=status, bytes_in=len(raw))
    if "json" in content_type and text.strip():
        try:
            data = cast(JsonValue, json.loads(text))
        except ValueError:
            return RawAnswer(status, text, bytes_out=len(body), bytes_in=len(raw))
        return RawAnswer(status, text, data, True, bytes_out=len(body), bytes_in=len(raw))
    return RawAnswer(status, text, bytes_out=len(body), bytes_in=len(raw))

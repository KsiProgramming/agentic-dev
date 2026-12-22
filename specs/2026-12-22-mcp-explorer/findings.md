# Spike findings (2026-12-22)

A throwaway script (not committed) connected through `guarded_client` with `mcp` 2.3.0, recording the messages on wrapped transport streams and the HTTP requests. Servers: a Python `MCPServer` stub, the reference server `@modelcontextprotocol/server-everything` 2.5.0 (Streamable HTTP) and DeepWiki (4.0.2). Each was tried with `mode="auto"` and `mode="legacy"`.

## The open questions

**Does a real server speak 2026-07-28?** Yes, both. The reference server and DeepWiki answer `server/discover` and negotiate 2026-07-28 with `mode="auto"`, and both still answer the `initialize` handshake (2025-11-25). So the modern path is tested on real servers, not only on our stub.

**What a server's request for sampling, roots or elicitation turns into.** It depends on the generation and on the server:

| Where | What happens |
|---|---|
| Handshake, server asks anyway (Python SDK server) | The request arrives as a JSON-RPC request. The client SDK answers `-32600` "Sampling not supported" (or "List roots …", "Elicitation …"). The tool call itself still succeeds if the server swallows the refusal |
| Handshake, reference server | It does not even list those tools to a client without the capability |
| 2026-07-28, Python SDK server | The server cannot send it (no back channel); nothing reaches the client |
| 2026-07-28, reference server | The call fails with `-32021`, naming the required capability |
| 2026-07-28, a server that embeds the request in an `input_required` result | The client SDK runs its default callbacks, which refuse |

So `client_request_refused` is raised for three signals, seen on the wire: an incoming sampling, roots or elicitation request, an error `-32021`, or a result with `resultType: "input_required"`. This does not depend on what the SDK raises.

**Do servers refuse the notification stream?** Yes. DeepWiki refuses `subscriptions/listen` on 2026-07-28 (`404`, `-32601`), and on the handshake it issues no session id, so the SDK never opens the GET stream. The Notifications tab has to say that only notifications sent during a request are shown. The session answer therefore says whether a stream is open.

## Per server

| | Python stub | Reference server | DeepWiki |
|---|---|---|---|
| 2026-07-28 capabilities | tools, resources, prompts (list changes, subscribe) | the same, plus logging, completions, extensions | tools, resources, prompts, logging, extensions |
| `ping` on 2026-07-28 | `-32601` | `-32601` | `-32601` |
| `ping` on the handshake | answered | answered | answered (about 1.6 s) |
| `server/discover` on 2026-07-28 | answered | answered | answered |
| Notification stream, 2026-07-28 | `listen` acknowledged | `listen` acknowledged | refused |
| Notification stream, handshake | GET, `200` | GET, `200` | none (no session id) |
| 75 s with nothing to send | still open | still open | not applicable |

## The guard and the long-lived stream

- Both real streams and the stub's survived 75 s idle because they send SSE keep-alives. A server that sends nothing would be cut by the 60 s read timeout.
- With today's guard, 1 MB in total ends the GET stream: after three 300 KB notifications `GuardedTransport.error` was `response_too_large`, which is also the field a later request's failure is read from. The SDK reconnects once and then gives up silently.
- The two streams are recognisable per request: the handshake's is a `GET`, the modern one a `POST` with the header `Mcp-Method: subscriptions/listen`.

## Wrapping the streams

It works on both generations: every message is seen, the handshake and `server/discover` included, and no credential is in any of them (it travels in HTTP headers). Two details:

- On 2026-07-28 the client writes `notifications/cancelled` to end a `listen`, and the transport swallows it: it is never sent. The History leaves it out.
- On 2026-07-28 a server sends log messages only to a request that asks for them (`io.modelcontextprotocol/logLevel` in `_meta`), so the explorer asks for `debug`. Progress needs a progress token, so calls pass one.

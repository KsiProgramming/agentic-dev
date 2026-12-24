# Team tools

A team can give its agents its own tools: calls to a service it hosts (an HTTP endpoint or a remote MCP server). You can use the API (below) or the **Tools** page in the console: add a connection (its secret is write-only), define a tool with the field builder, save it as a draft, Test it, and Publish it; then tick it in an agent node's "Team tools" or pick it in a tool node, which also pins its version in the workflow. An MCP connection's tools are listed with `GET /tool-connections/{id}/remote-tools`.

## Register a connection

`POST /tool-connections?workspace_id=...` with `{connection_id, name, kind: "http" | "mcp", base_url, auth: "none" | "bearer" | "header", header_name?, secret?}`. `base_url` must be https. The secret is stored encrypted and is never shown again; replace it with `PUT /tool-connections/{id}/secret`. The address, kind and auth of a connection never change: a new host is a new connection.

You can also start from a Markdown file: see [Definitions from Markdown](definitions-from-markdown.md).

## Define, test and publish a tool

`POST /tools` with the first version, `POST /tools/{id}/versions` for the next ones. A version names the connection, the `path` (HTTP: the call is `POST <base_url><path>` with the arguments as a JSON body) or the `remote_tool` (MCP: the definition is read from the server), a description, an input schema, whether it `writes`, and which of the three risk legs it has (private data, untrusted input, sends out). Test it with `POST /tools/{id}/versions/{n}/test`, then `POST /tools/{id}/publish`. Versions are never edited.

## Use it in a workflow

Pin it in the workflow's `custom_tools: [{"id": "lookup_owner", "version": 1}]`. An agent lists `custom.lookup_owner` in its `tools`. A tool that writes is used only as a `tool` node after a gate (`tool: custom.post_release_note`, with `args` or `args_from`, a JSON file an earlier step wrote). At the gate the person sees what will be sent; after approval it is sent once, with an `Idempotency-Key` header that stays the same if the step is retried (HTTP tools).

## Explore an MCP server

On the **Connections** tab, "Explore" on an MCP connection connects to the server and shows what it offers: its tools, resources and prompts, a History of every request with its response, and the notifications it sends. You can read a resource, render a prompt, try a tool (a call is real; the console asks first unless the server says the tool is read-only) and make a team tool from it. Secrets are redacted from what is shown and nothing is kept after the page is left. The platform does not answer the server's sampling, roots or elicitation requests. Only remote servers are explored.

## Reaching your service

The platform calls only public https addresses. For a service inside your network, an operator lists its range in `USER_TOOLS_ALLOWED_NETWORKS` (CIDR, comma separated) on the API and the worker; plain http is then allowed for hosts inside that list. Cloud metadata addresses are never allowed. Redirects are not followed. Answers are capped at 1 MB.

To try it locally, run `TEAM_TOOL_TOKEN=secret uv run python scripts/dev/team_tool_stub.py` (see its header) with `USER_TOOLS_ALLOWED_NETWORKS` set to the address the worker reaches it at.

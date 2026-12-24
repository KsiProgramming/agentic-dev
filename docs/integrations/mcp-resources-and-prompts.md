# MCP resources and prompts in flows

An MCP connection's server can offer resources (documents, records, files) and prompts. An agent in a workflow can read granted resources, and can take its instructions from a copy of a prompt that your team reviewed. Add the connection first (**Tools**, Connections) and look at what the server offers with **Explore**.

## Let an agent read resources

1. Open the workflow, select an agent and, under **Resources**, choose **Add**: an MCP connection, then a listed resource or template, or type a URI. Typing works when the server does not answer.
2. Say in your own words what the resource is for. The server's description is not copied: the agent is told only what you write.

An agent has at most 8 grants and reads nothing else. A template such as `docs://{page}` lets it choose `page`; only a `{+path}` value may hold `/`. A resource is read when the agent asks, so it shows what the server holds then. Because it is content from outside, a gate must stand before any step that sends something out.

The run's Activity shows each read, "(cut)" for text over 256 KB, or why nothing was read. Binary resources are not given to agents.

## Use a server's prompt as a team prompt

1. In **Explore**, Prompts, choose **Publish as team prompt**. The server renders the prompt once with a marker for each argument, and every marker found becomes a `{{argument}}` slot.
2. Read the report and the text. Where a server refused a marker, give sample values and place the slot by hand. A prompt that changes its wording with a value is captured for that value only.
3. Save the draft, then publish it.

In an agent node, switch **Instructions** to **Team prompt**, choose the published version and fill its arguments. A workflow keeps the version it was given. When the server changes its prompt, choose **Capture again** on the prompt's page, compare, publish the new version and click **Use vN** on the node.

Limits: 32,000 characters and 20 arguments. Text with hidden characters or HTML comments is refused. Images, audio and links in a prompt are left out and listed.

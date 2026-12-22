/** A made-up wiki shaped like a long server answer: pages, a folded file list, diagrams, tables
 * and code. About 140 KB. */

const DIAGRAMS = [
  "graph TB\n  A[Client] --> B[Service]<br/>\n  B --> C[(Store)]",
  "sequenceDiagram\n  Client->>Service: request\n  Service-->>Client: answer",
  "classDiagram\n  class Order {\n    <<interface>>\n    +total() int\n  }",
  "erDiagram\n  ORDER ||--o{ LINE : holds",
];

const PROSE =
  "The service takes a request, checks it against the rules of the order and writes the result. ";

export function wikiPage(n: number): string {
  return [
    `# Page: Part ${n}`,
    `# Part ${n}`,
    "<details>\n<summary>Relevant source files</summary>\n\nThe files used:\n\n- [README.md](README.md)\n- [app.sln](app.sln)\n\n</details>",
    `## How part ${n} works`,
    PROSE.repeat(20),
    "```mermaid\n" + DIAGRAMS[n % DIAGRAMS.length] + "\n```",
    "Sources: [README.md:1-78]()",
    "## Endpoints",
    "| Method | Path | What it does |\n|---|---|---|\n" +
      "| GET | /orders | Lists the orders<br/>newest first |\n".repeat(20),
    "```csharp\npublic sealed class Order\n{\n    public int Total { get; init; }\n}\n```",
    "## Rules",
    PROSE.repeat(30),
    "See [the request rules][rules] for the limits.",
    ...(n === 0 ? ["[rules]: https://example.com/rules"] : []),
  ].join("\n\n");
}

export const WIKI = Array.from({ length: 20 }, (_, n) => wikiPage(n)).join("\n\n");

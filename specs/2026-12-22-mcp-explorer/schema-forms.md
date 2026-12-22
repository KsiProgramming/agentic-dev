# Schema-driven forms and rendered output

Roadmap phase: 15.8 (added on 2026-12-22, after the user tried the explorer)
Branch: plan/15.8-mcp-explorer

This file holds the requirements, plan and validation of one addition to 15.8. The rest of the phase is in [requirements.md](requirements.md), [plan.md](plan.md) and [validation.md](validation.md).

## Context

A tool has an input schema and usually an output schema, but the console makes little use of either:

- **Input.** `parseSchema` (`web/src/forms/schema-form/schema.ts`) refuses a whole schema when it cannot draw one field, and the user gets a single JSON box for every argument.
- **Output.** `ResultView` (`web/src/tools/test-panel.tsx`) shows `JsonView` or plain text. Markdown is shown as source, and the output schema is only used for a check.

Measured on 2026-12-22 with the form's own parser, on 95 tools of 12 public MCP servers: **35 tools (37%) fall back to the JSON box**, and 91 declare an output schema. First reason per tool: a nested object (20), a list that is not a list of text (7), a string `format` such as a date (6), several kinds of value (2).

This breaks the phase's "with no JSON typed" for more than a third of real tools.

## Scope

### In scope

**Input: the form follows the schema.** One form engine, used in four places: the explorer's "Try it", the Test panel, a workflow tool node's `args`, and the options of a new run (built-in and published templates).

| Schema | Drawn as |
|---|---|
| `string` with `format` `date`, `date-time`, `time`, `email`, `uri` | The matching native input. A `date-time` is sent with its UTC offset. Any other format is a text field that names the format |
| `array` of `integer` or `number` | One value per line, each line checked |
| `object` with `properties` | A titled group of fields, nested |
| `array` of `object` (or of lists) | Repeatable groups with Add and Remove, within `minItems` and `maxItems` |
| `object` with only `additionalProperties` | Name and value rows |
| `anyOf` / `oneOf` | A choice of the kind of value, then that kind's field. `X or null` stays an optional X |
| `type` as a list (`["string", "null"]`) | The same as the `anyOf` it stands for |
| `const`, and `enum` with numbers, booleans or mixed values | A fixed value; a select that sends the value with its real type |
| Local `$ref` (`#/...`), simple `allOf` | Resolved or merged first |
| Anything else (no type, `not`, `if`, a recursive `$ref`, past the limits below) | A JSON field **for that one value**, with the reason |

- **The whole-tool JSON box goes away.** It stays only for a schema whose root is not an object.
- **Limits:** 6 levels and 200 fields. What is past them is a JSON field.
- **Order:** required fields first, then optional ones. With more than 4 optional fields, they sit under "Optional fields (N)", closed at first, which opens when one of them has an error.
- **What is sent.** An optional field with no default that the user did not fill in is left out. An optional group is off until added, so its own required fields do not block the call. For tools, an optional yes/no with no default has a "Not set" state.
- **Labels** come from `title`, else the property's name with `_` and camelCase split. `description` is the help text and the first `examples` value the placeholder.
- **Language inputs start in English**, the console's language (not the browser's), in the explorer's "Try it", the Test panel and a prompt's arguments. The field says "Set to English by the console" and can be changed or cleared. Never in a workflow node or a run's options: what they send must not change by itself. Only an argument named `lang`, `language` or `locale` (any case, or as the last word of the name) counts, and only when it chooses the language of the answer:
  - its choices include English: `en`, else an `en-*` one. This wins over the server's own default (MeteoSwiss: `de`);
  - it has no list of choices, is not described as a programming language or as a filter ("filter", "restrict"), and is `lang` or `locale`, or its description gives language codes: `en`.
  - Otherwise it stays empty: `language` is the programming language on Microsoft Learn and Context7, and a search filter on PubMed and Open Library.
- **Errors** show on the field they belong to, at any depth, and the first one gets the focus.

**Server hints (added on 2026-12-22 after the user's real run).** Real servers say in prose what their schema does not, so the form reads it and shows it, never as a rule:

- **Suggestions.** A list of text with no `enum` offers the field's `examples`, else the first quoted bracket list in its description with two or more usable items (at most 20, each at most 64 characters, in the first 6,000). They are buttons labelled "Examples from the server": click adds, click again removes, typing still works. Never a closed list and never validation.
- **"At least one of these".** A description of the field or the tool that says "at least one of a, b, or c" with exact property names, or an `anyOf` of `required`, puts those optional fields (two or more) outside the folded section under "At least one of these is needed", saying it was read from the server's description. It never blocks Run; the server decides.
- **Fields an error names.** After a failed call whose arguments matched the schema, a field the server's message names is marked "The server's message mentions this field.", the optional section opens and the first one is focused; the next run clears it. It never says the value is wrong. The rule against false matches: a distinct name (with `_`, `-`, a digit or camel case) matches as a whole word; a plain word such as `query` only when quoted or in backticks, beside "parameter", "field", "argument" or "property", or alone at the start of a line.
- **Where.** All three in "Try it" and the Test panel. Suggestions and the group also show in a workflow tool node and in run options, which use the same form: they change nothing that is saved or sent. Error marks need an answer, so only the first two have them.

**Output: Rendered and JSON.** The result of the explorer's "Try it" and of the Test panel has two views, **Rendered** (first) and **JSON**. The chosen view is kept for the next result on the page.

- **Rendered**
  - Text that is not JSON is Markdown, through `UntrustedMarkdown`. Text that looks like HTML or XML is shown as plain text, because `UntrustedMarkdown` drops raw HTML and would show nothing.
  - Structured data is drawn as labelled fields; a list of objects is a table from `md` and cards below; a list of plain values is a list. Labels and descriptions come from the output schema, else from the names.
  - When there is both text and data, the text comes first, then the data. When the data holds a list of records drawn as a table, the text only writes those rows out (at least 60% of the table's values are in it) and the call succeeded, the data comes first and the text is under it in a closed section, "The server's text". A text that says more than the table stays first and open. Text that is only the data as JSON is not repeated.
  - A nested value in a table cell is a count ("3 items") and its row opens to show it: JSON is never in a cell. Past 4 levels, `JsonView`.
  - Lists show 50 rows first, then "Show all N".
  - Data that does not match its output schema is still drawn from what was received; the schema check says what is wrong.
- **JSON:** the data in `JsonView`. For an answer with text only, the raw text, saying the server sent no JSON.
- Both views can be copied. A failed call shows its code and message in both.
- When there is text and data, a "Data" caption divides them. A failed call whose data is only an error object repeating its message shows the message in Rendered and the data in JSON. A field's help longer than 160 characters is not repeated under each value.
- In a list of records a row stays easy to scan: identifying columns (name, title, label, key, id) come first and long prose last, a text over 140 characters shows three lines with "Show more" (all of it stays in the page), and an address keeps to one line, cut at the end, with the whole address as its link text and tooltip.
- In a form, help over 160 characters shows two lines with "More"; a screen reader is given all of it, and what the form itself says ("One per line.") stays in sight.

### Out of scope

- **New kinds of template parameter.** The server binds seven flat kinds (15.2) and all are drawn today. The run sheet moves to the same form engine and loses its "cannot be shown here" error, but what can be published as a parameter does not change.
- Editing a tool's own schema (the field builder of 15.7).
- Rendered output in the run console and the artifact sheet.
- Showing images, or an MCP server's own UI resources: the page would load something the server chose.
- API changes. None should be needed; if one is, stop and ask.

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where it lives | Inside 15.8, same branch and PR | The user's choice; it is what makes "no JSON typed" true |
| Which screens | All four users of the form for input; the two test screens for output | The user's choice for input; the other two have no tool result to show |
| Library | Extend our `SchemaFields`; no form library added | It already follows the design system and `react-hook-form`; adding one means two ways to draw a field |
| Unknown schema | Refuse one field, never the form | One odd field cost the user the other ten |
| First view | Rendered | The user asked for a readable answer; JSON is one click away |
| Run options | Same payload as today, byte for byte | A run must not change because its form did |

### Long documents (added on 2026-12-22)

DeepWiki answers with 139,000 characters of Markdown, which the 100 KB limit showed as source. It is now read as a document.

- **Parts.** The text is split at headings outside code fences and open `<details>`; a part over 20,000 characters is cut at a blank line. Each part is within 100,000 characters, 5,000 marks (emphasis, link and tag openers, a comment opener counting fifty) and 20,000 table cells, the whole within 1,200,000 characters and 25,000 marks. Only a part past its limit is shown as written, saying so. Reference links and footnotes defined elsewhere are lent to the part that uses them; where it is written, a definition is left out only when it holds nothing but an address. The first three parts draw at once, the rest a few at a time; the whole text is in the page from the start, so find and "Copy the answer" work.
- **Contents.** A document over 5,000 characters with four headings or more has a contents list: beside the text in a wide box, staying in view and scrolling by itself, a "Contents" button above it in a narrow one. Levels 1 and 2 when there are more than 40 entries, else 1 to 3.
- **HTML.** Only `<details>`, `<summary>` and `<br>`, bare (an `open` is accepted and dropped), between blocks with blank lines around them, up to 5 levels deep; they are drawn by our own elements and nothing is copied from the source. Any other tag stays visible as text. No `rehype-raw`.
- **Diagrams.** A `mermaid` block is drawn when it comes into view, one at a time, with mermaid's `strict` level and no HTML labels, and shown as an image (`data:` SVG): a browser runs no script, follows no link and loads nothing from an image. The library draws in the page before that, so a source that could load or lead somewhere while it is measured is not drawn: over 20,000 characters, 400 lines or 600 edges, an address or `data:` or `javascript:` URL, an HTML tag (also written as an entity), `url(`, `@import` or a CSS escape, a `@{` shape, its own `%%{` or `---` settings, `click`, `href`, `link`, a sequence diagram's `properties` or `details`, or any backslash escape but `\n`. The filter is not the only guard: the console sends a `Content-Security-Policy` that lets every page load pictures, styles, fonts and frames from itself only (`web/next.config.ts`), so a source the filter misses still cannot call another host. It then shows as source with the reason, as does one mermaid cannot read. A diagram has "Show source", Copy and "Open large", is fitted to its box down to 70% of its size, and scrolls past that, saying that part is out of view. "Open large" is a dialog on the whole screen with the same image, fitted to it, with zoom (buttons, `+`, `-`, `0`), scrolling to move and Escape to close.
- **Code** has its language and a Copy button, and no syntax colours: colour means status.

## Rules for the build

- **Schemas and answers are data from another system** (principle 5, UI rule 11): text only, `http(s)` links only, no images, no HTML.
- **Property names are not paths.** A server may name a property `a.b`, `items[0]` or `__proto__`. Key the form's values by position, not by name, and build the arguments without touching a prototype.
- **Never lose a stored value.** A workflow node's saved `args` that the form cannot hold keep their value in that field's JSON editor. Opening a node must not change its spec.
- **The server still decides.** The client's checks are for guidance; the API's `input_valid` and `input_problem` stay the verdict.

## Plan

Continues the numbering of [plan.md](plan.md) after its last group. Each group leaves the project working.

### A. The schema model
- [x] Make `FieldSpec` recursive: groups, lists of groups, maps, unions, typed choices, number lists, formats, one-value JSON
- [x] Resolve local `$ref`, `allOf` and `type` lists, with the depth and field limits
- [x] `defaultValues`, `toZod`, `toParameters` and their inverse (saved arguments to form values) for every kind
- [x] Fixture `real-tool-schemas.json`: the 95 measured schemas with their server and date, descriptions removed
- [x] Regression test: the built-in templates and `schemas/fixtures/template-parameters.json` give the same payloads as before

### B. The fields
- [x] `SchemaFields` draws every kind; groups are `FieldSet`s with a legend; Add and Remove are real buttons that keep the focus in a sensible place
- [x] "Optional fields (N)"; focus on the first error, opening what hides it
- [x] Use it in the explorer, the Test panel, `ToolArgsForm` and both run sheets; remove the whole-tool fallback

### C. The output
- [x] `ResultOutput` with Rendered and JSON, used by `ResultView`
- [x] A component that draws data from a value and an optional schema (fields, tables, cards, lists, limits)

### D. Specs and proof
- [x] `roadmap.md` (15.8's row), `tech-stack.md` (Tools in the UI → Test and Known limits, MCP explorer → Screen, Published templates → UI, UI design system, a decisions-log row), `design-language.md` if a pattern is new, `CHANGELOG.md`; links to this file from the three others
- [x] The checks below, then a review by a second agent

## Validation

### Done when
> A tech lead tries a tool with dates, a nested object and a list of items on a real server without typing JSON, and reads the answer as text and tables, with the JSON one click away.

### Automated checks
- [x] All 95 real schemas give a form; the test prints how many fields fall back to JSON, and none does for the whole tool
- [x] Round trip for every kind: arguments → form values → the same arguments
- [x] An untouched optional field is not sent; an optional group that is off neither sends nor blocks
- [x] Language inputs on the real schemas: English on Wherbi, Open-Meteo, Kiwi and MeteoSwiss; empty on Microsoft Learn, Context7, PubMed and Open Library; a prompt's `lang` argument on the stub; nothing changed in a workflow node or a run's options, also with a French browser
- [x] Hostile names (`a.b`, `items[0]`, `__proto__`, `constructor`), a recursive `$ref`, and a schema past the limits
- [x] Run options: same payload as before for every built-in template and the shared fixture
- [x] Opening a workflow node with saved `args` makes no edit
- [x] Rendered output: Markdown, HTML shown as text, no image requested, `javascript:` not a link, text plus data, data that breaks its schema, an empty answer, a failure
- [x] `explorer.spec.ts`: fill a nested form on the stub, run it, switch Rendered and JSON; the same tool in the Test panel
- [x] Accessibility and layout specs for the nested form and both views; `pnpm lint`, `typecheck` and the whole web suite

### Manual checks (dev stack, no JSON typed)
- [x] `weather-open-meteo`: `openmeteo_get_forecast` with a start and an end date
- [x] `shopping-wherbi`: `optimize_basket` with two items
- [x] A run started from a built-in template and one from a published template send the same options as before (checked in the request; starting a run is not needed)
- [x] 375 and 1440 px, light and dark: the nested form, a table result, a Markdown result

### Inspection of every tab on real servers
Asked for by the user: open each tab and view in a browser on the final build, and read the text as a user would. Fix what is wrong in this phase and add a test for it, or list it with the reason.

Servers: Shopping (Wherbi), Weather (Open-Meteo), DeepWiki, the reference server, and at least four more from the measured list, chosen for what they add: PubMed (a prompt, long text), MeteoSwiss (prompts, other languages), Hugging Face, Microsoft Learn (Markdown with code), Open Library, Context7. Read-only tools only: never a cart, checkout, order or feedback tool.

| Tab or view | Look at |
|---|---|
| Overview | Long instructions, their line breaks and Markdown; name, version and capabilities |
| Tools | List and detail; long names; Markdown in descriptions and in field help; form; Rendered and JSON for at least two calls per server |
| Resources | Markdown, JSON, plain text, a template with a value, a binary one; front matter (`---`) at the top of a Markdown file |
| Prompts | Arguments, and the rendered messages, one with accents or another language |
| History | Requests and responses, nested nodes open and closed, a large body that was cut |
| Notifications | With entries, empty, and "not offered" |
| States | Connecting, empty, not offered, failed call, session ended |
| Test panel, tool page | The same Rendered and JSON output |

For each, check: no Markdown source, `\n`, `\"` or HTML entities showing where text is meant; no JSON inside JSON strings in Rendered; tables, lists and code blocks right; accents, emoji and non-Latin text intact; nothing cut without saying so; no overlap and no horizontal page scroll at 375 and 1440 px, light and dark.

- [x] Record the result as a table (server × tab: right, fixed, or listed) in `validation.md`, with what was fixed

### Merge criteria
- [ ] All of the above, plus those of [validation.md](validation.md)

### Server hints and documents (checked 2026-12-22)

- [x] Suggestions, groups and error marks on the real schemas and the real `openmeteo_get_forecast` error: unit and component tests, and the user's case in a browser (375 and 1440 px, light and dark)
- [x] A 139,000-character document from a real server: formatted, 57 of 59 diagrams drawn (the other two are not valid Mermaid and show as source), no request outside the console
- [x] Hostile Markdown and diagrams: unit tests and a real browser; the policy blocks outside pictures and styles
- [x] Two reviews by a second agent, and what they found fixed with a test each

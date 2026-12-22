/** Suggestions, "one of these is needed" and fields an error names, in the Test panel (15.8). */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import described from "@/forms/schema-form/fixtures/described-tool-schemas.json";
import { json, renderWithQueries, stubApi } from "@/testing/api";

import { TestPanel } from "./test-panel";
import { WS, testResult, toolVersion } from "./tool-fixtures";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

afterEach(() => vi.unstubAllGlobals());

const forecast = described.servers
  .find((s) => s.server === "weather-open-meteo")!
  .tools.find((t) => t.name === "openmeteo_get_forecast")!;

/** What the server answered the user who filled in latitude and longitude only. */
const ERROR =
  "Error: Provide at least one of current_variables, hourly_variables, or daily_variables — blank or whitespace-only entries do not count.\n\n(reason no_variables_requested)";

function show(...answers: object[]) {
  let call = 0;
  const fetch = stubApi({
    [`POST /tools/owner/versions/1/test?workspace_id=${WS}`]: () =>
      json(200, testResult(answers[Math.min(call++, answers.length - 1)])),
  });
  renderWithQueries(
    <TestPanel
      workspaceId={WS}
      baseUrl="http://api.test"
      version={toolVersion({
        input_schema: forecast.input_schema,
        description: forecast.description,
      })}
      onTested={vi.fn()}
    />,
  );
  return fetch;
}

const box = (name: string) =>
  screen.getByLabelText(name, { selector: "input, textarea" }) as HTMLTextAreaElement;
const sent = async (fetch: ReturnType<typeof stubApi>, i: number) =>
  (
    await fetch.mock.calls
      .filter(([r]) => r.method === "POST")
      [i]![0].clone()
      .json()
  ).arguments;
const run = () => fireEvent.click(screen.getByRole("button", { name: "Run test" }));
const examples = () =>
  screen.getByRole("group", { name: "Daily variables Examples from the server" });

test("a click adds an example, another takes it out, and typed lines stay", async () => {
  const fetch = show({});
  fireEvent.change(box("Latitude"), { target: { value: "49.007" } });
  fireEvent.change(box("Longitude"), { target: { value: "1.896" } });
  fireEvent.change(box("Daily variables"), { target: { value: "my_own" } });
  const max = within(examples()).getByRole("button", { name: "temperature_2m_max" });
  fireEvent.click(max);
  fireEvent.click(within(examples()).getByRole("button", { name: "precipitation_sum" }));
  expect(box("Daily variables").value).toBe("my_own\ntemperature_2m_max\nprecipitation_sum");
  expect(max.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(max);
  expect(max.getAttribute("aria-pressed")).toBe("false");
  run();

  await screen.findByText("The call succeeded");
  expect((await sent(fetch, 0)).daily_variables).toEqual(["my_own", "precipitation_sum"]);
});

test("the three fields are in sight and Run is never blocked by the rule", async () => {
  const fetch = show({});
  const group = screen.getByRole("group", { name: "At least one of these is needed" });
  for (const name of ["Current variables", "Hourly variables", "Daily variables"]) {
    expect(within(group).getByRole("textbox", { name }).closest("[hidden]")).toBeNull();
  }
  fireEvent.change(box("Latitude"), { target: { value: "1" } });
  fireEvent.change(box("Longitude"), { target: { value: "1" } });
  run();
  await screen.findByText("The call succeeded");
  expect(await sent(fetch, 0)).not.toHaveProperty("daily_variables");
});

test("an error marks the fields it names and takes the keyboard there, until the next run", async () => {
  show({ ok: false, code: "http_error", text: ERROR }, {});
  fireEvent.change(box("Latitude"), { target: { value: "49.007" } });
  fireEvent.change(box("Longitude"), { target: { value: "1.896" } });
  run();

  const said = "The server's message mentions this field.";
  await waitFor(() => expect(screen.getAllByText(said)).toHaveLength(3));
  await waitFor(() => expect(document.activeElement).toBe(box("Current variables")));
  const described = box("Current variables").getAttribute("aria-describedby")!.split(" ");
  expect(document.getElementById(described[0]!)!.textContent).toBe(said);
  expect(box("Current variables").getAttribute("aria-invalid")).toBeNull();
  expect(box("Latitude").getAttribute("data-mentioned")).toBeNull();

  run();
  await screen.findByText("The call succeeded");
  expect(screen.queryByText(said)).toBeNull();
});

test("a folded field an error names is opened; arguments never sent mark nothing", async () => {
  show(
    { ok: false, input_valid: false, text: "past_days is wrong" },
    { ok: false, text: "past_days must be 92 or less." },
  );
  fireEvent.change(box("Latitude"), { target: { value: "1" } });
  fireEvent.change(box("Longitude"), { target: { value: "1" } });
  run();
  await screen.findByText("The call failed");
  const folded = screen.getByRole("button", { name: /^Optional fields/ });
  expect(folded.getAttribute("aria-expanded")).toBe("false");
  run();
  await waitFor(() => expect(folded.getAttribute("aria-expanded")).toBe("true"));
  await waitFor(() => expect(document.activeElement).toBe(box("Past days (optional)")));
});

test("long help shows two lines until More, and the whole text is what the field is described by", () => {
  show({});
  const field = box("Daily variables");
  const help = field
    .getAttribute("aria-describedby")!
    .split(" ")
    .map((id) => document.getElementById(id)!);
  const text = help.map((e) => e.textContent).join(" ");
  expect(text).toContain(
    "At least one of current_variables, hourly_variables, or daily_variables is required.",
  );
  expect(text).toContain("One per line.");
  expect(help.some((e) => e.querySelector(".line-clamp-2"))).toBe(true);
  // What the form says is outside the cut.
  expect(
    help.some((e) => e.querySelector(".line-clamp-2")?.textContent?.includes("One per line.")),
  ).toBe(false);
  const more = screen.getAllByRole("button", { name: /^More about / })[0]!;
  fireEvent.click(more);
  expect(more.getAttribute("aria-expanded")).toBe("true");
});

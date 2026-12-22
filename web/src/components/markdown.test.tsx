import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { UntrustedMarkdown } from "./markdown";

test("server Markdown keeps no raw HTML, no image and no link into the app", () => {
  const text = [
    "# Title",
    "<script>window.x = 1</script><b>bold</b>",
    "![pixel](https://tracker.example/p.png)",
    "[outside](https://example.com/docs) [query](?step=1) [path](/runs) [js](javascript:alert(1)) [rel](http:/runs) [rq](https:?step=1)",
  ].join("\n\n");
  const { container } = render(<UntrustedMarkdown text={text} />);

  expect(screen.getByText("Title")).toBeTruthy();
  expect(container.querySelector("script, b, img")).toBeNull();
  const links = [...container.querySelectorAll("a")];
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["https://example.com/docs"]);
  expect(links[0]!.getAttribute("rel")).toBe("noreferrer");
  expect(screen.getByText("query").closest("a")).toBeNull();
});

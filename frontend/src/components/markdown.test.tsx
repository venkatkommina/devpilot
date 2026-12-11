import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { Markdown, safeUrl } from "./markdown";

afterEach(cleanup);

function html(markdown: string): HTMLElement {
  return render(<Markdown>{markdown}</Markdown>).container;
}

test("renders ordinary markdown", () => {
  const root = html("**bold** and `code`\n\n- one\n- two\n\n```py\nprint(1)\n```");
  expect(root.querySelector("strong")?.textContent).toBe("bold");
  expect(root.querySelectorAll("li")).toHaveLength(2);
  expect(root.querySelector("pre code")?.textContent).toContain("print(1)");
});

test("raw HTML is shown as text and never becomes elements", () => {
  const root = html(
    '<script>alert(1)</script>\n\n<img src=x onerror="alert(1)">\n\n<iframe src="https://evil.example"></iframe>\n\n<a href="javascript:alert(1)" onclick="x()">hi</a>',
  );
  expect(root.querySelector("script, img, iframe")).toBeNull();
  expect(root.querySelector("[onerror], [onclick]")).toBeNull();
  expect(root.querySelector("a")).toBeNull();
  expect(root.textContent).toContain("<script>");
});

test.each([
  "javascript:alert(1)",
  "JaVaScRiPt:alert(1)",
  "  javascript:alert(1)",
  "data:text/html,<script>alert(1)</script>",
  "vbscript:msgbox(1)",
  "file:///etc/passwd",
  "//evil.example/x",
  "/relative/path",
  "#fragment",
])("drops the unsafe link target %s", (target) => {
  const root = html(`[click](${target.replace(/ /g, "%20")}) and [ref][1]\n\n[1]: ${target.replace(/ /g, "%20")}`);
  const anchor = root.querySelector("a");
  expect(anchor?.getAttribute("href") ?? null).toBeNull();
  expect(root.textContent).toContain("click");
});

test("keeps http, https and mailto links and hardens them", () => {
  const root = html("[a](https://github.com/o/n) [b](http://example.com) [c](mailto:x@example.com)");
  const anchors = [...root.querySelectorAll("a")];
  expect(anchors.map((a) => a.getAttribute("href"))).toEqual([
    "https://github.com/o/n",
    "http://example.com",
    "mailto:x@example.com",
  ]);
  for (const anchor of anchors) {
    expect(anchor.getAttribute("target")).toBe("_blank");
    expect(anchor.getAttribute("rel")).toBe("noopener noreferrer nofollow");
  }
});

test("images are not loaded", () => {
  const root = html("![tracker](https://evil.example/pixel.png)");
  expect(root.querySelector("img")).toBeNull();
  expect(root.textContent).toContain("[image: tracker]");
});

test("safeUrl", () => {
  expect(safeUrl("https://x.test/a?b=c")).toBe("https://x.test/a?b=c");
  expect(safeUrl("not a url")).toBe("");
  expect(safeUrl("javascript:1")).toBe("");
});

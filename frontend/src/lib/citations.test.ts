import { expect, test } from "vitest";
import { citationLabel, citationUrl } from "./citations";

const base = { commit_sha: "4e11127abc", verified: true };

test("links to the pinned commit and the exact lines", () => {
  expect(citationUrl("pallets", "markupsafe", { ...base, path: "src/markupsafe/__init__.py", start_line: 10, end_line: 42 })).toBe(
    "https://github.com/pallets/markupsafe/blob/4e11127abc/src/markupsafe/__init__.py#L10-L42",
  );
});

test("a single line has no range", () => {
  const citation = { ...base, path: "a.py", start_line: 7, end_line: 7 };
  expect(citationUrl("o", "n", citation)).toBe("https://github.com/o/n/blob/4e11127abc/a.py#L7");
  expect(citationLabel(citation)).toBe("a.py:7");
});

test("escapes characters that would change the URL", () => {
  const url = citationUrl("o", "n", { ...base, path: "docs/a b/#x?.md", start_line: 1, end_line: 2 });
  expect(url).toBe("https://github.com/o/n/blob/4e11127abc/docs/a%20b/%23x%3F.md#L1-L2");
});

test("always points at github.com", () => {
  const url = citationUrl("../evil", "n", { ...base, path: "//evil.com/x", start_line: 1, end_line: 1 });
  expect(new URL(url).origin).toBe("https://github.com");
});

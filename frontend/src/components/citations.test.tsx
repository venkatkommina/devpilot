import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { Citations } from "./citations";

afterEach(cleanup);

const repo = { owner: "pallets", name: "markupsafe" };
const verified = { path: "src/a.py", start_line: 10, end_line: 20, commit_sha: "abc123", verified: true };
const unverified = { path: "src/b.py", start_line: 5, end_line: 5, commit_sha: "abc123", verified: false };

test("links each citation to the pinned commit and lines", () => {
  render(<Citations citations={[verified, unverified]} repo={repo} />);
  const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
  expect(links).toEqual([
    "https://github.com/pallets/markupsafe/blob/abc123/src/a.py#L10-L20",
    "https://github.com/pallets/markupsafe/blob/abc123/src/b.py#L5",
  ]);
});

test("unverified citations are visibly different and explained", () => {
  render(<Citations citations={[verified, unverified]} repo={repo} />);
  const [good, bad] = screen.getAllByRole("link");
  expect(good.textContent).toContain("verified");
  expect(good.textContent).not.toContain("unverified");
  expect(good.className).toContain("border-green");
  expect(bad.textContent).toContain("unverified");
  expect(bad.className).toContain("border-dashed");
  expect(screen.getByText(/did not read in this run/)).toBeTruthy();
});

test("no note when everything is verified, nothing when there are no citations", () => {
  const { container, rerender } = render(<Citations citations={[verified]} repo={repo} />);
  expect(screen.queryByText(/did not read in this run/)).toBeNull();
  rerender(<Citations citations={[]} repo={repo} />);
  expect(container.textContent).toBe("");
});

test("without the repository the labels are shown without links", () => {
  render(<Citations citations={[verified]} repo={null} />);
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByText("src/a.py:10-20")).toBeTruthy();
});

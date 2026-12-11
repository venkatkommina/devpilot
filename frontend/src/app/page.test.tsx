import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ApiError } from "@/lib/errors";
import { page, push, renderWithApi } from "@/test-utils";
import Home from "./page";

vi.mock("next/navigation", async () => {
  const utils = await import("@/test-utils");
  return { useRouter: () => ({ push: utils.push }), useParams: () => utils.params };
});

beforeEach(() => push.mockClear());
afterEach(cleanup);

const repo = {
  id: "r1",
  owner: "pallets",
  name: "markupsafe",
  default_branch: "main",
  description: "Safely add untrusted strings to HTML",
  html_url: "https://github.com/pallets/markupsafe",
};
const conversation = {
  id: "c1",
  repository_id: "r1",
  snapshot_id: "s1",
  commit_sha: "4e11127abcdef",
  title: "Where is escape defined?",
  created_at: "2026-12-11T10:00:00Z",
};

test("lists repositories and conversations", async () => {
  renderWithApi(<Home />, {
    listRepositories: async () => page([repo]),
    listConversations: async () => page([conversation]),
  });

  expect(await screen.findByText("pallets/markupsafe", { selector: "span" })).toBeTruthy();
  expect(await screen.findByText("Where is escape defined?")).toBeTruthy();
  expect(screen.getByText(/pallets\/markupsafe · /)).toBeTruthy();
  expect(screen.getByText("4e11127")).toBeTruthy();
});

test("shows empty states", async () => {
  renderWithApi(<Home />, {
    listRepositories: async () => page([]),
    listConversations: async () => page([]),
  });

  expect(await screen.findByText(/No repositories yet/)).toBeTruthy();
  expect(await screen.findByText("No conversations yet.")).toBeTruthy();
});

test("shows an error with retry when the list fails", async () => {
  const list = vi
    .fn()
    .mockRejectedValueOnce(new ApiError(0, "network", "Network error", ""))
    .mockResolvedValue(page([repo]));
  renderWithApi(<Home />, { listRepositories: list, listConversations: async () => page([]) });

  expect(await screen.findByText("Can't reach the server")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("pallets/markupsafe", { selector: "span" })).toBeTruthy();
});

test("connecting a repository opens its page", async () => {
  const connect = vi.fn(async () => ({ repository: repo, snapshot: {} }));
  renderWithApi(<Home />, {
    listRepositories: async () => page([]),
    listConversations: async () => page([]),
    connectRepository: connect,
  });

  fireEvent.change(screen.getByLabelText("GitHub repository URL"), {
    target: { value: " https://github.com/pallets/markupsafe " },
  });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));

  await waitFor(() => expect(push).toHaveBeenCalledWith("/repositories/r1"));
  expect(connect).toHaveBeenCalledWith("https://github.com/pallets/markupsafe", undefined);
});

test("connect shows the server's reason when it is refused", async () => {
  renderWithApi(<Home />, {
    listRepositories: async () => page([]),
    listConversations: async () => page([]),
    connectRepository: async () => {
      throw new ApiError(404, "/problems/github-repository-not-found", "Repository not found", "Missing or private.");
    },
  });

  fireEvent.change(screen.getByLabelText("GitHub repository URL"), { target: { value: "https://github.com/a/b" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));

  expect(await screen.findByText("Missing or private.")).toBeTruthy();
  expect(push).not.toHaveBeenCalled();
});

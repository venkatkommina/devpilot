import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { page, push, renderWithApi } from "@/test-utils";
import RepositoryPage from "./page";

vi.mock("next/navigation", async () => {
  const utils = await import("@/test-utils");
  return { useRouter: () => ({ push: utils.push }), useParams: () => utils.params };
});

beforeEach(() => push.mockClear());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const snapshot = (status: string, extra = {}) => ({
  id: "s1",
  commit_sha: "4e11127abcdef",
  ref: "main",
  status,
  file_count: status === "ready" ? 47 : null,
  error: null,
  created_at: "2026-12-11T10:00:00Z",
  ingested_at: null,
  ...extra,
});
const repo = (latest_snapshot: unknown) => ({
  id: "id-1",
  owner: "pallets",
  name: "markupsafe",
  default_branch: "main",
  description: null,
  html_url: "https://github.com/pallets/markupsafe",
  latest_snapshot,
});

test("polls ingestion until the repository is ready", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const get = vi
    .fn()
    .mockResolvedValueOnce(repo(snapshot("pending")))
    .mockResolvedValueOnce(repo(snapshot("ingesting")))
    .mockResolvedValue(repo(snapshot("ready")));
  renderWithApi(<RepositoryPage />, { getRepository: get, listConversations: async () => page([]) });

  expect(await screen.findByText(/Queued/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "New conversation" }).hasAttribute("disabled")).toBe(true);

  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(await screen.findByText(/Reading files/)).toBeTruthy();
  await act(() => vi.advanceTimersByTimeAsync(2100));
  expect(await screen.findByText(/47 files indexed/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "New conversation" }).hasAttribute("disabled")).toBe(false);

  const calls = get.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(get.mock.calls.length).toBe(calls);
});

test("a failed ingestion shows its error and can be retried", async () => {
  const connect = vi.fn(async () => ({}));
  renderWithApi(<RepositoryPage />, {
    getRepository: async () => repo(snapshot("failed", { error: "Archive too large." })),
    listConversations: async () => page([]),
    connectRepository: connect,
  });

  expect(await screen.findByText("Archive too large.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(connect).toHaveBeenCalledWith("https://github.com/pallets/markupsafe", "main"),
  );
});

test("starting a conversation opens it", async () => {
  renderWithApi(<RepositoryPage />, {
    getRepository: async () => repo(snapshot("ready")),
    listConversations: async () => page([]),
    createConversation: async () => ({ id: "c9" }),
  });

  fireEvent.click(await screen.findByRole("button", { name: "New conversation" }).then(async (b) => {
    await waitFor(() => expect(b.hasAttribute("disabled")).toBe(false));
    return b;
  }));
  await waitFor(() => expect(push).toHaveBeenCalledWith("/conversations/c9"));
});

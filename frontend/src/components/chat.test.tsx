import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ApiContext } from "./providers";
import { Chat } from "./chat";
import type { Api } from "@/lib/api";
import { ApiError } from "@/lib/errors";
import type { Citation, ConversationDetail, RunSummary } from "@/lib/types";

vi.mock("next/navigation", async () => {
  const utils = await import("@/test-utils");
  return { useRouter: () => ({ push: utils.push }), useParams: () => utils.params };
});

afterEach(cleanup);

const repository = {
  id: "r1",
  owner: "pallets",
  name: "markupsafe",
  default_branch: "main",
  description: null,
  html_url: "https://github.com/pallets/markupsafe",
  latest_snapshot: null,
};

function conversation(overrides: Partial<ConversationDetail> = {}): ConversationDetail {
  return {
    id: "c1",
    repository_id: "r1",
    snapshot_id: "s1",
    commit_sha: "4e11127abcdef",
    title: "Auth",
    created_at: "2026-12-11T10:00:00Z",
    messages: [],
    latest_run: null,
    ...overrides,
  };
}

function frame(id: number, type: string, data: object = {}) {
  return `id: ${id}\nevent: ${type}\ndata: ${JSON.stringify({ run_id: "run1", ...data })}\n\n`;
}

const citations: Citation[] = [
  { path: "src/markupsafe/__init__.py", start_line: 10, end_line: 20, commit_sha: "4e11127abcdef", verified: true },
  { path: "src/made_up.py", start_line: 1, end_line: 3, commit_sha: "4e11127abcdef", verified: false },
];

const fullRun = [
  frame(1, "run.started", { model: "m" }),
  frame(2, "plan.created", { steps: ["Search for escape", "Read the file"] }),
  frame(3, "tool.started", { tool_call_id: "t1", tool_name: "search_code", arguments: { query: "escape" } }),
  frame(4, "tool.completed", { tool_call_id: "t1", tool_name: "search_code", latency_ms: 85, summary: "3 matches" }),
  frame(5, "answer.delta", { text: "It is " }),
  frame(6, "answer.delta", { text: "in `escape`." }),
  frame(7, "answer.completed", { message_id: "a1", content: "It is in `escape`.", citations }),
  frame(8, "run.completed", { status: "succeeded", input_tokens: 1, output_tokens: 1, tool_call_count: 1 }),
].join("");

function sse(text: string) {
  return async () => new Response(text, { headers: { "Content-Type": "text/event-stream" } });
}

function renderChat(api: Partial<Record<keyof Api, unknown>>, detail = conversation()) {
  const full = { getRepository: async () => repository, ...api };
  return render(
    <ApiContext value={full as unknown as Api}>
      <Chat conversation={detail} />
    </ApiContext>,
  );
}

function ask(text: string) {
  fireEvent.change(screen.getByLabelText("Your question"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

const submitted = (content = "Where is escape?") => ({
  message: { id: "m1", role: "user", content, run_id: null, citations: null, created_at: "2026-12-11T10:01:00Z" },
  run: { id: "run1", status: "queued" },
});

test("asking streams the timeline, then the answer with its citations", async () => {
  const submitMessage = vi.fn(async () => submitted());
  renderChat({ submitMessage, openEvents: sse(fullRun) });

  ask("Where is escape?");

  expect(await screen.findByText("It is in", { exact: false })).toBeTruthy();
  await waitFor(() => expect(screen.getByRole("button", { name: "Ask" }).hasAttribute("disabled")).toBe(true));

  const links = await screen.findAllByRole("link", { name: /src\/(markupsafe|made_up)/ });
  expect(links.map((a) => a.getAttribute("href"))).toEqual([
    "https://github.com/pallets/markupsafe/blob/4e11127abcdef/src/markupsafe/__init__.py#L10-L20",
    "https://github.com/pallets/markupsafe/blob/4e11127abcdef/src/made_up.py#L1-L3",
  ]);
  expect(links[1].textContent).toContain("unverified");

  expect(submitMessage).toHaveBeenCalledWith("c1", "Where is escape?", expect.stringMatching(/^[0-9a-f-]{36}$/));
  fireEvent.click(screen.getByText(/Steps · 1 tool call/));
  const tools = within(screen.getByRole("list", { name: "Tool calls" }));
  expect(tools.getByText("search_code")).toBeTruthy();
  expect(tools.getByText("85 ms")).toBeTruthy();
  expect(screen.getByText("Search for escape")).toBeTruthy();
  await waitFor(() => expect(screen.getByLabelText("Your question").hasAttribute("disabled")).toBe(false));
});

test("shows tool calls while the run is still going, and offers cancel", async () => {
  const live = [
    frame(1, "run.started", { model: "m" }),
    frame(2, "tool.started", { tool_call_id: "t1", tool_name: "read_file", arguments: { path: "a.py" } }),
  ].join("");
  const cancelRun = vi.fn(async () => ({}));
  const hang = async (_last: number | null, signal: AbortSignal) => {
    let sent = false;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (!sent) {
          sent = true;
          controller.enqueue(new TextEncoder().encode(live));
          return;
        }
        return new Promise<void>((_resolve, reject) =>
          signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))),
        );
      },
    });
    return new Response(body);
  };
  renderChat({ submitMessage: async () => submitted(), openEvents: hang, cancelRun });

  ask("Where is escape?");

  expect(await screen.findByText("read_file")).toBeTruthy();
  expect(screen.getByLabelText("running")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(cancelRun).toHaveBeenCalledWith("run1"));
  expect(await screen.findByText("You cancelled this question.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
});

test("reattaches to a running run after a reload and replays it", async () => {
  const openEvents = vi.fn(sse(fullRun));
  const latest_run: RunSummary = { id: "run1", status: "running", error_code: null, error_message: null };
  renderChat(
    { openEvents },
    conversation({
      latest_run,
      messages: [{ id: "m1", role: "user", content: "Where is escape?", run_id: null, citations: null, created_at: "x" }],
    }),
  );

  expect(screen.getByText("Where is escape?")).toBeTruthy();
  expect(await screen.findByText("It is in", { exact: false })).toBeTruthy();
  expect(openEvents).toHaveBeenCalledWith("run1", null, expect.anything());
  expect(screen.getAllByText("It is in", { exact: false })).toHaveLength(1);
});

test("a run that failed before the reload is shown", async () => {
  renderChat(
    {},
    conversation({
      latest_run: { id: "run1", status: "timed_out", error_code: "timeout", error_message: "x" },
      messages: [{ id: "m1", role: "user", content: "Q", run_id: null, citations: null, created_at: "x" }],
    }),
  );
  expect(screen.getByText("Timed out")).toBeTruthy();
  expect(screen.getByText(/took too long/)).toBeTruthy();
  expect(screen.getByLabelText("Your question").hasAttribute("disabled")).toBe(false);
});

test("an old failed run is not shown once the question was answered", () => {
  renderChat(
    {},
    conversation({
      latest_run: { id: "run1", status: "failed", error_code: "llm_error", error_message: "x" },
      messages: [
        { id: "m1", role: "user", content: "Q", run_id: null, citations: null, created_at: "x" },
        { id: "m2", role: "assistant", content: "A", run_id: "run1", citations: [], created_at: "x" },
      ],
    }),
  );
  expect(screen.queryByText("Run failed")).toBeNull();
});

test("a run that fails while streaming shows why", async () => {
  const failed = [
    frame(1, "run.started", { model: "m" }),
    frame(2, "run.failed", { status: "failed", error_code: "llm_rate_limited", message: "429" }),
  ].join("");
  renderChat({ submitMessage: async () => submitted(), openEvents: sse(failed) });
  ask("Q");
  expect(await screen.findByText("Run failed")).toBeTruthy();
  expect(screen.getByText(/rate limiting/)).toBeTruthy();
  expect(screen.getByLabelText("Your question").hasAttribute("disabled")).toBe(false);
});

test.each([
  [new ApiError(429, "/problems/rate-limited", "Too Many Requests", "", 12), /12 seconds/],
  [new ApiError(429, "/problems/daily-budget-exhausted", "Budget", "", 7200), /resets in 2 hours/],
  [new ApiError(409, "/problems/run-already-active", "Conflict", ""), /already running/],
  [new ApiError(0, "network", "Network error", ""), /Can't reach the server/],
])("a refused question explains itself: %#", async (error, text) => {
  renderChat({
    submitMessage: async () => {
      throw error;
    },
  });
  ask("Q");
  expect(await screen.findByText(text)).toBeTruthy();
  expect(screen.getByLabelText<HTMLTextAreaElement>("Your question").value).toBe("Q");
});

test("a lost stream can be reconnected", async () => {
  const open = vi
    .fn()
    .mockRejectedValueOnce(new ApiError(404, "/problems/run-not-found", "Run not found", "Gone."))
    .mockImplementation(sse(fullRun));
  renderChat({ submitMessage: async () => submitted(), openEvents: open });
  ask("Q");
  expect(await screen.findByText("Gone.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));
  expect(await screen.findByText("It is in", { exact: false })).toBeTruthy();
});

test("an assistant message from a past run loads its steps on demand", async () => {
  const getRun = vi.fn(async () => ({
    id: "run0",
    status: "succeeded",
    model: "m",
    tool_calls: [{ id: "t", tool_name: "read_file", status: "succeeded", latency_ms: 40 }],
  }));
  renderChat(
    { getRun },
    conversation({
      messages: [
        { id: "m1", role: "user", content: "Q", run_id: null, citations: null, created_at: "x" },
        { id: "m2", role: "assistant", content: "A", run_id: "run0", citations, created_at: "x" },
      ],
    }),
  );
  expect(getRun).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Steps"));
  expect(await screen.findByText("read_file")).toBeTruthy();
  expect(screen.getByText("40 ms")).toBeTruthy();
});

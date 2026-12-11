import { describe, expect, test } from "vitest";
import { ApiError } from "./errors";
import { applyEvent, followRun, newRunView, type RunEvent } from "./run-events";

const enc = new TextEncoder();

function frame(id: number, type: string, data: object = {}): string {
  return `id: ${id}\nevent: ${type}\ndata: ${JSON.stringify({ run_id: "r", ...data })}\n\n`;
}

function response(text: string, { cut = false }: { cut?: boolean } = {}): Response {
  let sent = false;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (!sent) {
        sent = true;
        controller.enqueue(enc.encode(text));
      } else if (cut) controller.error(new TypeError("network error"));
      else controller.close();
    },
  });
  return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
}

const noSleep = () => Promise.resolve();

describe("followRun", () => {
  test("stops at the terminal event", async () => {
    const events: RunEvent[] = [];
    await followRun({
      open: async () => response(frame(1, "run.started") + frame(2, "run.completed")),
      onEvent: (event) => events.push(event),
      signal: new AbortController().signal,
      sleep: noSleep,
    });
    expect(events.map((e) => e.type)).toEqual(["run.started", "run.completed"]);
  });

  test("reconnects with Last-Event-ID after the connection drops", async () => {
    const seen: (number | null)[] = [];
    const responses = [
      response(frame(10, "run.started") + frame(12, "tool.started"), { cut: true }),
      response(frame(12, "tool.started") + frame(15, "run.completed")),
    ];
    const events: RunEvent[] = [];
    await followRun({
      open: async (lastId) => {
        seen.push(lastId);
        return responses.shift()!;
      },
      onEvent: (event) => events.push(event),
      signal: new AbortController().signal,
      sleep: noSleep,
    });
    expect(seen).toEqual([null, 12]);
    expect(events.map((e) => e.id)).toEqual([10, 12, 15]);
  });

  test("reconnects when the server closes the stream before the terminal event", async () => {
    let calls = 0;
    await followRun({
      open: async () => (++calls === 1 ? response(frame(1, "run.started")) : response(frame(2, "run.completed"))),
      onEvent: () => undefined,
      signal: new AbortController().signal,
      sleep: noSleep,
    });
    expect(calls).toBe(2);
  });

  test("does not retry a refusal", async () => {
    let calls = 0;
    const open = async () => {
      calls++;
      throw new ApiError(404, "/problems/run-not-found", "Run not found", "");
    };
    await expect(
      followRun({ open, onEvent: () => undefined, signal: new AbortController().signal, sleep: noSleep }),
    ).rejects.toMatchObject({ status: 404 });
    expect(calls).toBe(1);
  });

  test("gives up after repeated failures", async () => {
    let calls = 0;
    const open = async () => {
      calls++;
      throw new ApiError(0, "network", "Network error", "");
    };
    await expect(
      followRun({
        open,
        onEvent: () => undefined,
        signal: new AbortController().signal,
        sleep: noSleep,
        maxFailures: 3,
      }),
    ).rejects.toMatchObject({ kind: "network" });
    expect(calls).toBe(4);
  });

  test("backs off between attempts", async () => {
    const delays: number[] = [];
    const responses = [response(""), response(""), response(frame(1, "run.completed"))];
    await followRun({
      open: async () => responses.shift()!,
      onEvent: () => undefined,
      signal: new AbortController().signal,
      sleep: async (ms) => void delays.push(ms),
    });
    expect(delays).toEqual([500, 1000]);
  });

  test("returns quietly when aborted", async () => {
    const controller = new AbortController();
    const open = async () => {
      controller.abort();
      throw new DOMException("aborted", "AbortError");
    };
    await expect(
      followRun({ open, onEvent: () => undefined, signal: controller.signal, sleep: noSleep }),
    ).resolves.toBeUndefined();
  });

  test("skips frames it has already seen and malformed ones", async () => {
    const events: RunEvent[] = [];
    await followRun({
      open: async () =>
        response(
          frame(5, "run.started") + "id: 5\nevent: dup\ndata: {}\n\n" + "id: 6\nevent: bad\ndata: nope\n\n" + frame(7, "run.completed"),
        ),
      onEvent: (event) => events.push(event),
      signal: new AbortController().signal,
      sleep: noSleep,
    });
    expect(events.map((e) => e.id)).toEqual([5, 7]);
  });
});

describe("applyEvent", () => {
  const ev = (id: number, type: string, data: Record<string, unknown> = {}): RunEvent => ({
    id,
    type,
    data,
  });

  test("builds the timeline from events", () => {
    const events = [
      ev(1, "run.started", { model: "m" }),
      ev(2, "plan.created", { steps: ["look", "answer"] }),
      ev(3, "tool.started", { tool_call_id: "t1", tool_name: "read_file", arguments: { path: "a" } }),
      ev(4, "tool.completed", { tool_call_id: "t1", latency_ms: 85, summary: "a lines 1-9" }),
      ev(5, "tool.started", { tool_call_id: "t2", tool_name: "search_code", arguments: {} }),
      ev(6, "tool.failed", { tool_call_id: "t2", error_code: "x", message: "bad query" }),
      ev(7, "answer.delta", { text: "Hel" }),
      ev(8, "answer.delta", { text: "lo" }),
    ];
    const state = events.reduce(applyEvent, newRunView("r"));
    expect(state.status).toBe("running");
    expect(state.plan).toEqual(["look", "answer"]);
    expect(state.tools).toMatchObject([
      { name: "read_file", status: "succeeded", latencyMs: 85, summary: "a lines 1-9" },
      { name: "search_code", status: "failed", error: "bad query" },
    ]);
    expect(state.answer).toBe("Hello");
    expect(state.lastEventId).toBe(8);
  });

  test("is idempotent when events are replayed", () => {
    const events = [ev(1, "run.started"), ev(2, "answer.delta", { text: "a" })];
    const once = events.reduce(applyEvent, newRunView("r"));
    const twice = events.reduce(applyEvent, once);
    expect(twice.answer).toBe("a");
  });

  test("completes with the final answer and citations", () => {
    const citations = [{ path: "a.py", start_line: 1, end_line: 2, commit_sha: "s", verified: true }];
    const state = [
      ev(1, "answer.delta", { text: "draft" }),
      ev(2, "answer.completed", { message_id: "m", content: "final", citations }),
      ev(3, "run.completed", { status: "succeeded" }),
    ].reduce(applyEvent, newRunView("r"));
    expect(state.status).toBe("succeeded");
    expect(state.final).toEqual({ messageId: "m", content: "final", citations });
  });

  test.each(["failed", "cancelled", "timed_out"])("records a %s run", (status) => {
    const state = applyEvent(
      newRunView("r", "running"),
      ev(1, "run.failed", { status, error_code: "timeout", message: "too slow" }),
    );
    expect(state.status).toBe(status);
    expect(state.error).toEqual({ code: "timeout", message: "too slow" });
  });
});

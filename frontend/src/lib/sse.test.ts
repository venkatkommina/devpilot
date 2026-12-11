import { expect, test } from "vitest";
import { parseSse, type SseFrame } from "./sse";

function streamOf(chunks: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(typeof chunk === "string" ? encoder.encode(chunk) : chunk);
      }
      controller.close();
    },
  });
}

async function collect(chunks: (string | Uint8Array)[]): Promise<SseFrame[]> {
  const frames: SseFrame[] = [];
  for await (const frame of parseSse(streamOf(chunks))) frames.push(frame);
  return frames;
}

test("parses id, event and data", async () => {
  const frames = await collect(['id: 7\nevent: tool.started\ndata: {"a":1}\n\n']);
  expect(frames).toEqual([{ id: "7", event: "tool.started", data: '{"a":1}' }]);
});

test("handles frames split across chunks at any byte", async () => {
  const text = 'id: 1\nevent: answer.delta\ndata: {"text":"héllo"}\n\nid: 2\nevent: run.completed\ndata: {}\n\n';
  const bytes = new TextEncoder().encode(text);
  const chunks = Array.from(bytes, (byte) => Uint8Array.of(byte));
  const frames = await collect(chunks);
  expect(frames.map((f) => [f.id, f.event])).toEqual([
    ["1", "answer.delta"],
    ["2", "run.completed"],
  ]);
  expect(JSON.parse(frames[0].data)).toEqual({ text: "héllo" });
});

test("ignores heartbeat comments", async () => {
  const frames = await collect([": ping\n\n", "id: 3\nevent: x\ndata: {}\n\n", ": ping\n\n"]);
  expect(frames).toHaveLength(1);
});

test("joins multi-line data and accepts CRLF and CR line endings", async () => {
  expect(await collect(["id: 1\r\nevent: x\r\ndata: a\r\ndata: b\r\n\r\n"])).toEqual([
    { id: "1", event: "x", data: "a\nb" },
  ]);
  expect(await collect(["id: 2\revent: y\rdata: c\r\r"])).toEqual([
    { id: "2", event: "y", data: "c" },
  ]);
});

test("a CRLF split between chunks is one line break", async () => {
  const frames = await collect(["id: 1\r", "\nevent: x\r", "\ndata: {}\r", "\n\r", "\n"]);
  expect(frames).toEqual([{ id: "1", event: "x", data: "{}" }]);
});

test("drops a frame the stream ended in the middle of", async () => {
  expect(await collect(["id: 1\nevent: x\ndata: {}\n\nid: 2\nevent: y\ndata: {"])).toHaveLength(1);
});

test("strips a byte order mark", async () => {
  const frames = await collect(["﻿id: 1\nevent: x\ndata: {}\n\n"]);
  expect(frames[0].id).toBe("1");
});

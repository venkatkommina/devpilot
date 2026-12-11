export interface SseFrame {
  id: string | null;
  event: string;
  data: string;
}

export async function* parseSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseFrame> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let id: string | null = null;
  let event = "";
  let data: string[] = [];
  let first = true;

  const line = (text: string): SseFrame | null => {
    if (text === "") {
      const frame = data.length ? { id, event: event || "message", data: data.join("\n") } : null;
      event = "";
      data = [];
      return frame;
    }
    if (text.startsWith(":")) return null;
    const colon = text.indexOf(":");
    const field = colon === -1 ? text : text.slice(0, colon);
    let value = colon === -1 ? "" : text.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "id" && !value.includes("\0")) id = value;
    else if (field === "event") event = value;
    else if (field === "data") data.push(value);
    return null;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        if (buffer.endsWith("\r")) {
          const frame = line(buffer.slice(0, -1));
          if (frame) yield frame;
        }
        return;
      }
      buffer += decoder.decode(value, { stream: true });
      if (first) {
        buffer = buffer.replace(/^﻿/, "");
        first = false;
      }
      // a trailing \r may be the first half of \r\n, so keep it for the next chunk
      const lines = buffer.split(/\r\n|\n|\r(?!$)/);
      buffer = lines.pop() ?? "";
      for (const text of lines) {
        const frame = line(text);
        if (frame) yield frame;
      }
    }
  } finally {
    reader.cancel().catch(() => undefined);
  }
}

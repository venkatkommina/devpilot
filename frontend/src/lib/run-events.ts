import { ApiError } from "./errors";
import { parseSse } from "./sse";
import type { Citation, RunStatus, ToolCall } from "./types";

export type RunEvent = { id: number; type: string; data: Record<string, unknown> };

const TERMINAL = new Set(["run.completed", "run.failed"]);
export const isTerminal = (event: RunEvent) => TERMINAL.has(event.type);

export interface FollowOptions {
  open: (lastEventId: number | null, signal: AbortSignal) => Promise<Response>;
  onEvent: (event: RunEvent) => void;
  signal: AbortSignal;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  maxFailures?: number;
}

function defaultSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (clearTimeout(timer), resolve()), { once: true });
  });
}

const RETRYABLE_STATUS = (error: ApiError) => error.status === 0 || error.status >= 500;

// Reads a run's event stream until its terminal event, reconnecting with Last-Event-ID when the
// connection drops. Rejects when the server refuses (not found, bad key) or keeps failing.
export async function followRun(options: FollowOptions): Promise<void> {
  const { open, onEvent, signal, sleep = defaultSleep, maxFailures = 8 } = options;
  let lastId: number | null = null;
  let failures = 0;

  while (!signal.aborted) {
    try {
      const response = await open(lastId, signal);
      if (!response.body) throw new ApiError(0, "network", "Network error", "");
      for await (const frame of parseSse(response.body)) {
        const id = Number(frame.id);
        if (!Number.isInteger(id) || (lastId !== null && id <= lastId)) continue;
        let data: unknown;
        try {
          data = JSON.parse(frame.data);
        } catch {
          continue;
        }
        if (typeof data !== "object" || data === null) continue;
        lastId = id;
        failures = 0;
        const event = { id, type: frame.event, data: data as Record<string, unknown> };
        onEvent(event);
        if (isTerminal(event)) return;
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof ApiError && !RETRYABLE_STATUS(error)) throw error;
      if (!(error instanceof ApiError) && !(error instanceof TypeError)) throw error;
    }
    if (signal.aborted) return;
    if (++failures > maxFailures) throw new ApiError(0, "network", "Network error", "");
    await sleep(Math.min(500 * 2 ** (failures - 1), 5000), signal);
  }
}

export interface ToolStep {
  id: string;
  name: string;
  arguments: unknown;
  status: "running" | "succeeded" | "failed";
  latencyMs: number | null;
  summary: string | null;
  error: string | null;
}

export interface RunView {
  runId: string;
  status: RunStatus;
  lastEventId: number;
  model: string | null;
  plan: string[];
  tools: ToolStep[];
  answer: string;
  error: { code: string | null; message: string | null } | null;
  final: { messageId: string; content: string; citations: Citation[] } | null;
}

export function newRunView(runId: string, status: RunStatus = "queued"): RunView {
  return {
    runId,
    status,
    lastEventId: 0,
    model: null,
    plan: [],
    tools: [],
    answer: "",
    error: null,
    final: null,
  };
}

export function viewFromRun(run: {
  id: string;
  status: RunStatus;
  model: string;
  tool_calls: ToolCall[];
}): RunView {
  return {
    ...newRunView(run.id, run.status),
    model: run.model,
    tools: run.tool_calls.map((call) => ({
      id: call.id,
      name: call.tool_name,
      arguments: null,
      status: call.status === "failed" ? "failed" : call.status === "running" ? "running" : "succeeded",
      latencyMs: call.latency_ms,
      summary: null,
      error: null,
    })),
  };
}

export const isActive = (status: RunStatus) => status === "queued" || status === "running";

const str = (value: unknown): string | null => (typeof value === "string" ? value : null);

function patchTool(tools: ToolStep[], id: string, patch: Partial<ToolStep>): ToolStep[] {
  return tools.map((tool) => (tool.id === id ? { ...tool, ...patch } : tool));
}

export function applyEvent(state: RunView, event: RunEvent): RunView {
  if (event.id <= state.lastEventId) return state;
  const next = { ...state, lastEventId: event.id };
  const { data } = event;
  switch (event.type) {
    case "run.started":
      return { ...next, status: "running", model: str(data.model) };
    case "plan.created":
      return { ...next, plan: Array.isArray(data.steps) ? data.steps.map(String) : [] };
    case "tool.started": {
      const id = String(data.tool_call_id);
      if (state.tools.some((tool) => tool.id === id)) return next;
      const step: ToolStep = {
        id,
        name: String(data.tool_name),
        arguments: data.arguments ?? null,
        status: "running",
        latencyMs: null,
        summary: null,
        error: null,
      };
      return { ...next, tools: [...state.tools, step] };
    }
    case "tool.completed":
      return {
        ...next,
        tools: patchTool(state.tools, String(data.tool_call_id), {
          status: "succeeded",
          latencyMs: typeof data.latency_ms === "number" ? data.latency_ms : null,
          summary: str(data.summary),
        }),
      };
    case "tool.failed":
      return {
        ...next,
        tools: patchTool(state.tools, String(data.tool_call_id), {
          status: "failed",
          error: str(data.message) ?? str(data.error_code),
        }),
      };
    case "answer.delta":
      return { ...next, answer: state.answer + (str(data.text) ?? "") };
    case "answer.completed":
      return {
        ...next,
        answer: str(data.content) ?? state.answer,
        final: {
          messageId: String(data.message_id),
          content: str(data.content) ?? state.answer,
          citations: Array.isArray(data.citations) ? (data.citations as Citation[]) : [],
        },
      };
    case "run.completed":
      return { ...next, status: "succeeded" };
    case "run.failed": {
      const status = str(data.status);
      return {
        ...next,
        status: status === "cancelled" || status === "timed_out" ? status : "failed",
        error: { code: str(data.error_code), message: str(data.message) },
      };
    }
    default:
      return next;
  }
}

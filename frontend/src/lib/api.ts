import { ApiError } from "./errors";
import type {
  ConnectResponse,
  Conversation,
  ConversationDetail,
  Page,
  Repository,
  RepositoryDetail,
  Run,
  Snapshot,
  SubmitResponse,
  User,
} from "./types";

// localhost, not 127.0.0.1: the session cookie needs the UI and API to be the same site
export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/+$/, "");

const PREFIX = "/api/v1";

// where the sign-in link goes: the browser visits the API, which sends it on to GitHub
export function signInUrl(next: string, baseUrl: string = API_BASE_URL): string {
  return `${baseUrl}${PREFIX}/auth/github/login?${new URLSearchParams({ next })}`;
}

export interface ApiOptions {
  baseUrl?: string;
  getKey: () => string | null;
  onInvalidKey?: () => void;
  onSignedOut?: () => void;
  fetch?: typeof fetch;
}

async function problem(response: Response): Promise<ApiError> {
  let body: Record<string, unknown> = {};
  try {
    body = (await response.json()) as Record<string, unknown>;
  } catch {
    // not JSON, e.g. a proxy error page
  }
  const retry = Number(response.headers.get("Retry-After"));
  return new ApiError(
    response.status,
    typeof body.type === "string" ? body.type : "about:blank",
    typeof body.title === "string" ? body.title : response.statusText,
    typeof body.detail === "string" ? body.detail : "",
    Number.isFinite(retry) && retry > 0 ? retry : null,
  );
}

export function createApi(options: ApiOptions) {
  const base = (options.baseUrl ?? API_BASE_URL) + PREFIX;
  const doFetch = options.fetch ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function send(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    const key = options.getKey();
    if (key) headers.set("X-DevPilot-Access-Key", key);
    // the API refuses a signed-in write without this, so that other sites can't forge one
    if (init.method && init.method !== "GET") headers.set("X-DevPilot-CSRF", "1");
    let response: Response;
    try {
      response = await doFetch(base + path, { ...init, headers, credentials: "include" });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") throw error;
      throw new ApiError(0, "network", "Network error", "");
    }
    if (!response.ok) {
      const error = await problem(response);
      if (error.kind === "invalid-access-key") options.onInvalidKey?.();
      if (error.kind === "not-signed-in") options.onSignedOut?.();
      throw error;
    }
    return response;
  }

  async function json<T>(path: string, init?: RequestInit, signal?: AbortSignal): Promise<T> {
    return (await send(path, { ...init, signal })).json() as Promise<T>;
  }

  const post = (path: string, body?: unknown, headers?: Record<string, string>) =>
    json<never>(path, {
      method: "POST",
      headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
    });

  const page = (path: string, params: Record<string, string | undefined>, cursor?: string | null) => {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries({ ...params, cursor: cursor ?? undefined })) {
      if (value) query.set(name, value);
    }
    const text = query.toString();
    return text ? `${path}?${text}` : path;
  };

  return {
    me: (signal?: AbortSignal) => json<User>("/auth/me", undefined, signal),
    signOut: async () => {
      await send("/auth/logout", { method: "POST" });
    },
    connectRepository: (url: string, ref?: string) =>
      post("/repositories", { url, ref: ref || undefined }) as Promise<ConnectResponse>,
    listRepositories: (cursor?: string | null, signal?: AbortSignal) =>
      json<Page<Repository>>(page("/repositories", {}, cursor), undefined, signal),
    getRepository: (id: string, signal?: AbortSignal) =>
      json<RepositoryDetail>(`/repositories/${id}`, undefined, signal),
    getSnapshot: (id: string, signal?: AbortSignal) =>
      json<Snapshot>(`/snapshots/${id}`, undefined, signal),
    listConversations: (repositoryId?: string, cursor?: string | null, signal?: AbortSignal) =>
      json<Page<Conversation>>(
        page("/conversations", { repository_id: repositoryId }, cursor),
        undefined,
        signal,
      ),
    createConversation: (repositoryId: string) =>
      post("/conversations", { repository_id: repositoryId }) as Promise<Conversation>,
    getConversation: (id: string, signal?: AbortSignal) =>
      json<ConversationDetail>(`/conversations/${id}`, undefined, signal),
    submitMessage: (conversationId: string, content: string, idempotencyKey: string) =>
      post(`/conversations/${conversationId}/messages`, { content }, {
        "Idempotency-Key": idempotencyKey,
      }) as Promise<SubmitResponse>,
    getRun: (id: string, signal?: AbortSignal) => json<Run>(`/runs/${id}`, undefined, signal),
    cancelRun: (id: string) => post(`/runs/${id}/cancel`) as Promise<Run>,
    openEvents: (runId: string, lastEventId: number | null, signal: AbortSignal) =>
      send(`/runs/${runId}/events`, {
        signal,
        headers: {
          Accept: "text/event-stream",
          ...(lastEventId === null ? {} : { "Last-Event-ID": String(lastEventId) }),
        },
      }),
  };
}

export type Api = ReturnType<typeof createApi>;

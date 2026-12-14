import { expect, test, vi } from "vitest";
import { createApi, signInUrl } from "./api";
import { ApiError, describeError } from "./errors";

function problem(status: number, type: string, extra: HeadersInit = {}): Response {
  return new Response(JSON.stringify({ type, title: "T", status, detail: "D" }), {
    status,
    headers: { "Content-Type": "application/problem+json", ...extra },
  });
}

function setup(respond: () => Response | Promise<Response>, key: string | null = "secret") {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => respond());
  const onInvalidKey = vi.fn();
  const onSignedOut = vi.fn();
  const api = createApi({
    baseUrl: "http://api.test",
    getKey: () => key,
    onInvalidKey,
    onSignedOut,
    fetch,
  });
  return { api, fetch, onInvalidKey, onSignedOut };
}

test("sends the access key header and builds the URL", async () => {
  const { api, fetch } = setup(() => Response.json({ items: [], next_cursor: null }));
  await api.listConversations("repo-1", "abc");
  const [url, init] = fetch.mock.calls[0];
  expect(url).toBe("http://api.test/api/v1/conversations?repository_id=repo-1&cursor=abc");
  expect(new Headers(init?.headers).get("X-DevPilot-Access-Key")).toBe("secret");
});

test("omits the header when there is no key", async () => {
  const { api, fetch } = setup(() => Response.json({ items: [], next_cursor: null }), null);
  await api.listRepositories();
  expect(new Headers(fetch.mock.calls[0][1]?.headers).has("X-DevPilot-Access-Key")).toBe(false);
});

test("a rejected key is reported", async () => {
  const { api, onInvalidKey } = setup(() => problem(401, "/problems/invalid-access-key"));
  await expect(api.listRepositories()).rejects.toMatchObject({ kind: "invalid-access-key" });
  expect(onInvalidKey).toHaveBeenCalledOnce();
});

test("every request carries the session cookie, and only writes the CSRF header", async () => {
  const { api, fetch } = setup(() => Response.json({}));
  await api.listRepositories();
  await api.cancelRun("r1");
  await api.openEvents("r1", null, new AbortController().signal);

  expect(fetch.mock.calls.map(([, init]) => init?.credentials)).toEqual([
    "include",
    "include",
    "include",
  ]);
  expect(fetch.mock.calls.map(([, init]) => new Headers(init?.headers).get("X-DevPilot-CSRF"))).toEqual(
    [null, "1", null],
  );
});

test("being signed out is reported", async () => {
  const { api, onSignedOut, onInvalidKey } = setup(() => problem(401, "/problems/not-signed-in"));
  await expect(api.listRepositories()).rejects.toMatchObject({ kind: "not-signed-in" });
  expect(onSignedOut).toHaveBeenCalledOnce();
  expect(onInvalidKey).not.toHaveBeenCalled();
});

test("builds the sign-in link with an encoded return path", () => {
  expect(signInUrl("/repositories/r1", "http://api.test")).toBe(
    "http://api.test/api/v1/auth/github/login?next=%2Frepositories%2Fr1",
  );
});

test("submits a message with an idempotency key", async () => {
  const { api, fetch } = setup(() => Response.json({}, { status: 202 }));
  await api.submitMessage("c1", "hi", "key-1");
  const init = fetch.mock.calls[0][1];
  expect(new Headers(init?.headers).get("Idempotency-Key")).toBe("key-1");
  expect(init?.body).toBe('{"content":"hi"}');
});

test("parses problem+json, including Retry-After", async () => {
  const { api } = setup(() => problem(429, "/problems/rate-limited", { "Retry-After": "42" }));
  const error = await api.listRepositories().catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 429, kind: "rate-limited", retryAfter: 42 });
});

test("a failed fetch becomes a network error", async () => {
  const { api } = setup(() => Promise.reject(new TypeError("Failed to fetch")));
  await expect(api.listRepositories()).rejects.toMatchObject({ kind: "network" });
});

test("a non-JSON error body still produces an error", async () => {
  const { api } = setup(() => new Response("<html>Bad gateway</html>", { status: 502 }));
  await expect(api.listRepositories()).rejects.toMatchObject({ status: 502, kind: "other" });
});

test("opens the event stream with Last-Event-ID", async () => {
  const { api, fetch } = setup(() => new Response("", { status: 200 }));
  await api.openEvents("r1", 41, new AbortController().signal);
  const [url, init] = fetch.mock.calls[0];
  expect(url).toBe("http://api.test/api/v1/runs/r1/events");
  expect(new Headers(init?.headers).get("Last-Event-ID")).toBe("41");
});

test.each([
  [429, "/problems/rate-limited", 30, "Too many requests", /30 seconds/],
  [429, "/problems/daily-budget-exhausted", 7200, "Daily budget used up", /2 hours/],
  [409, "/problems/run-already-active", null, "A question is already running", /cancel/],
  [429, "/problems/user-budget-exhausted", 7200, "Your daily budget is used up", /2 hours/],
  [429, "/problems/too-many-active-runs", null, "Too many questions running", /cancel/],
  [503, "/problems/llm-not-configured", null, "No model configured", /no language model/],
  [0, "network", null, "Can't reach the server", /waking up/],
])("describes %s %s", (status, type, retry, title, message) => {
  const notice = describeError(new ApiError(status, type, "T", "D", retry));
  expect(notice.title).toBe(title);
  expect(notice.message).toMatch(message);
});

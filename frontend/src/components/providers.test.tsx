import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { saveAccessKey } from "@/lib/access-key";
import { Providers, useApi } from "./providers";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  saveAccessKey(null);
  window.history.replaceState(null, "", "/");
});

const problem = (type: string) =>
  Response.json({ type, title: "T", status: 401 }, { status: 401 });

// answers by path, like the API would in one of its modes
function serve(respond: (path: string, init?: RequestInit) => Response) {
  const fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) =>
    respond(new URL(String(url)).pathname.replace("/api/v1", ""), init),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

function Page() {
  const api = useApi();
  return (
    <>
      <p>The page</p>
      <button onClick={() => api.listRepositories().catch(() => {})}>Load</button>
    </>
  );
}

const renderApp = () =>
  render(
    <Providers>
      <Page />
    </Providers>,
  );

test("signed out offers GitHub sign-in that comes back to the same page", async () => {
  window.history.replaceState(null, "", "/conversations/c1");
  serve(() => problem("/problems/not-signed-in"));
  renderApp();

  const link = await screen.findByRole("link", { name: "Sign in with GitHub" });
  const url = new URL(link.getAttribute("href")!);
  expect(url.pathname).toBe("/api/v1/auth/github/login");
  expect(url.searchParams.get("next")).toBe("/conversations/c1");
  expect(screen.queryByText("The page")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

test.each([
  ["not_allowed", /isn't allowed/],
  ["expired", /took too long/],
  ["something_new", /didn't work/],
])("explains a failed sign-in: %s", async (code, message) => {
  window.history.replaceState(null, "", `/?auth_error=${code}`);
  serve(() => problem("/problems/not-signed-in"));
  renderApp();

  expect((await screen.findByRole("alert")).textContent).toMatch(message);
});

test("shows who is signed in, and signs them out", async () => {
  const fetch = serve((path) =>
    path === "/auth/me"
      ? Response.json({ id: "u1", login: "octocat" })
      : new Response(null, { status: 204 }),
  );
  renderApp();

  expect(await screen.findByText("octocat")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

  expect(await screen.findByRole("link", { name: "Sign in with GitHub" })).toBeTruthy();
  expect(screen.queryByText("octocat")).toBeNull();
  const [url, init] = fetch.mock.calls.at(-1)!;
  expect(String(url)).toMatch(/\/auth\/logout$/);
  expect(init?.method).toBe("POST");
});

test("a failed sign out says so and stays signed in", async () => {
  serve((path) =>
    path === "/auth/me"
      ? Response.json({ id: "u1", login: "octocat" })
      : new Response("", { status: 502 }),
  );
  renderApp();

  fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));

  expect((await screen.findByRole("alert")).textContent).toMatch(/Couldn't sign out/);
  expect(screen.getByText("The page")).toBeTruthy();
});

test("a session that ends mid-use asks to sign in again", async () => {
  let signedIn = true;
  serve((path) => {
    if (!signedIn) return problem("/problems/not-signed-in");
    return path === "/auth/me"
      ? Response.json({ id: "u1", login: "octocat" })
      : Response.json({ items: [], next_cursor: null });
  });
  renderApp();
  await screen.findByText("octocat");

  signedIn = false;
  fireEvent.click(screen.getByRole("button", { name: "Load" }));

  expect(await screen.findByRole("link", { name: "Sign in with GitHub" })).toBeTruthy();
});

test("with the access key, asks for it and shows no sign out", async () => {
  const fetch = serve((path, init) => {
    const key = new Headers(init?.headers).get("X-DevPilot-Access-Key");
    // there are no auth routes in this mode, only a bare 401
    if (path === "/auth/me") return Response.json({ error: "invalid_token" }, { status: 401 });
    return key === "secret"
      ? Response.json({ items: [], next_cursor: null })
      : problem("/problems/invalid-access-key");
  });
  renderApp();

  fireEvent.click(await screen.findByRole("button", { name: "Load" }));
  fireEvent.change(await screen.findByLabelText("Access key"), { target: { value: "secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));

  expect(await screen.findByText("The page")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Sign in with GitHub" })).toBeNull();
  await waitFor(() => expect(fetch.mock.calls.length).toBeGreaterThan(2));
});

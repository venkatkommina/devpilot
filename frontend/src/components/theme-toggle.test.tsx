import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { themeScript } from "@/lib/theme";
import { ThemeToggle } from "./theme-toggle";

const stored = new Map<string, string>();

beforeEach(() => {
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => stored.set(key, value),
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  stored.clear();
  document.documentElement.removeAttribute("data-theme");
});

// what the browser does with the script in <head> on every page load
const load = () => new Function(themeScript)();
const theme = () => document.documentElement.getAttribute("data-theme");
const toggle = () => screen.getByRole("switch", { name: "Dark theme" });

test("dark is the default, even when the system prefers light", () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("light") }));
  load();
  render(<ThemeToggle />);

  expect(theme()).toBe("dark");
  expect(toggle().getAttribute("aria-checked")).toBe("true");
});

test("toggles between dark and light and remembers the choice", () => {
  load();
  render(<ThemeToggle />);

  fireEvent.click(toggle());
  expect(theme()).toBe("light");
  expect(toggle().getAttribute("aria-checked")).toBe("false");
  expect(stored.get("devpilot:theme")).toBe("light");

  fireEvent.click(toggle());
  expect(theme()).toBe("dark");
  expect(toggle().getAttribute("aria-checked")).toBe("true");
  expect(stored.get("devpilot:theme")).toBe("dark");
});

test("a stored choice is applied on load", () => {
  stored.set("devpilot:theme", "light");
  load();
  render(<ThemeToggle />);

  expect(theme()).toBe("light");
  expect(toggle().getAttribute("aria-checked")).toBe("false");
});

test("still works when storage is blocked", () => {
  const blocked = () => {
    throw new Error("blocked");
  };
  vi.stubGlobal("localStorage", { getItem: blocked, setItem: blocked });
  load();
  render(<ThemeToggle />);

  expect(theme()).toBe("dark");
  fireEvent.click(toggle());
  expect(theme()).toBe("light");
});

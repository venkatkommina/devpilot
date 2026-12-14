export type Theme = "dark" | "light";

const STORAGE_KEY = "devpilot:theme";

// Runs in <head> before the first paint. Anything but a stored "light" means dark.
export const themeScript = `(function(){var t="dark";try{if(localStorage.getItem("${STORAGE_KEY}")==="light")t="light"}catch(e){}document.documentElement.setAttribute("data-theme",t)})()`;

const listeners = new Set<() => void>();

export function subscribeTheme(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function currentTheme(): Theme {
  return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}

export function setTheme(theme: Theme): void {
  document.documentElement.setAttribute("data-theme", theme);
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // storage blocked: the choice lasts until the page is reloaded
  }
  listeners.forEach((listener) => listener());
}

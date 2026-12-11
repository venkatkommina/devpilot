const STORAGE_KEY = "devpilot.access-key";

// kept in memory too, so it still works when storage is unavailable (private mode)
let memory: string | null = null;

export function loadAccessKey(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY) ?? memory;
  } catch {
    return memory;
  }
}

export function saveAccessKey(key: string | null): void {
  memory = key;
  try {
    if (key) sessionStorage.setItem(STORAGE_KEY, key);
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // memory only
  }
}

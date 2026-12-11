import { useCallback, useEffect, useEffectEvent, useState } from "react";

interface State<T> {
  key: string;
  data?: T;
  error?: unknown;
}

// Loads when `key` changes. `reload` fetches again without discarding what is on screen.
export function useAsync<T>(key: string, load: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState<State<T>>({ key: "" });
  const [reloads, setReloads] = useState(0);
  const run = useEffectEvent(load);

  useEffect(() => {
    const controller = new AbortController();
    run(controller.signal).then(
      (data) => setState({ key, data }),
      (error) => {
        if (controller.signal.aborted) return;
        // keep what is on screen when only a refresh failed
        setState((previous) => ({ key, error, data: previous.key === key ? previous.data : undefined }));
      },
    );
    return () => controller.abort();
  }, [key, reloads]);

  const reload = useCallback(() => setReloads((count) => count + 1), []);
  const current = state.key === key;
  return {
    data: current ? state.data : undefined,
    error: current ? state.error : undefined,
    loading: !current,
    reload,
  };
}

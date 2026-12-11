import { useState } from "react";
import { useAsync } from "./use-async";
import type { Page } from "./types";

export function usePaged<T>(
  key: string,
  fetchPage: (cursor: string | null, signal: AbortSignal) => Promise<Page<T>>,
) {
  const first = useAsync(key, (signal) => fetchPage(null, signal));
  const [more, setMore] = useState<{ key: string; items: T[]; cursor: string | null } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<unknown>(null);

  const extra = more?.key === key ? more : null;
  const cursor = extra ? extra.cursor : (first.data?.next_cursor ?? null);

  async function loadMore() {
    if (!cursor) return;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await fetchPage(cursor, new AbortController().signal);
      setMore({ key, items: [...(extra?.items ?? []), ...page.items], cursor: page.next_cursor });
    } catch (error) {
      setMoreError(error);
    } finally {
      setLoadingMore(false);
    }
  }

  return {
    items: first.data ? [...first.data.items, ...(extra?.items ?? [])] : undefined,
    loading: first.loading,
    error: first.error,
    reload: first.reload,
    hasMore: cursor !== null,
    loadMore,
    loadingMore,
    moreError,
  };
}

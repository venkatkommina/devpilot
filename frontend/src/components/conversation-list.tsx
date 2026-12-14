import Link from "next/link";
import type { Conversation } from "@/lib/types";
import { Empty, ErrorNotice, Loading } from "./states";

export function ConversationList({
  items,
  loading,
  error,
  hasMore,
  loadingMore,
  moreError,
  onLoadMore,
  repoLabels,
}: {
  items: Conversation[] | undefined;
  loading: boolean;
  error: unknown;
  hasMore: boolean;
  loadingMore: boolean;
  moreError: unknown;
  onLoadMore: () => void;
  repoLabels?: Map<string, string>;
}) {
  if (error && !items) return <ErrorNotice error={error} />;
  if (loading || !items) return <Loading />;
  if (items.length === 0) return <Empty>No conversations yet.</Empty>;
  return (
    <>
      <ul className="divide-y divide-line">
        {items.map((conversation) => (
          <li key={conversation.id}>
            <Link
              href={`/conversations/${conversation.id}`}
              className="-mx-3 flex flex-col gap-1 rounded-lg px-3 py-3 hover:bg-subtle"
            >
              <span className="line-clamp-2 text-sm font-medium wrap-anywhere">
                {conversation.title ?? "Untitled conversation"}
              </span>
              <span className="text-xs text-muted wrap-anywhere">
                {repoLabels?.get(conversation.repository_id) && `${repoLabels.get(conversation.repository_id)} · `}
                <code>{conversation.commit_sha.slice(0, 7)}</code> ·{" "}
                {new Date(conversation.created_at).toLocaleString()}
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {moreError ? <ErrorNotice error={moreError} onRetry={onLoadMore} /> : null}
      {hasMore && (
        <button onClick={onLoadMore} disabled={loadingMore} className="text-action self-start text-sm disabled:opacity-50">
          {loadingMore ? "Loading…" : "Show more"}
        </button>
      )}
    </>
  );
}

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
      <ul className="divide-y divide-gray-200 rounded border border-gray-200">
        {items.map((conversation) => (
          <li key={conversation.id}>
            <Link href={`/conversations/${conversation.id}`} className="flex flex-col gap-0.5 p-3 hover:bg-gray-50">
              <span className="truncate text-sm font-medium">{conversation.title ?? "Untitled conversation"}</span>
              <span className="text-xs text-gray-500">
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
        <button onClick={onLoadMore} disabled={loadingMore} className="self-start text-sm underline disabled:opacity-50">
          {loadingMore ? "Loading…" : "Show more"}
        </button>
      )}
    </>
  );
}

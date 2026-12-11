"use client";

import Link from "next/link";
import { ConnectForm } from "@/components/connect-form";
import { ConversationList } from "@/components/conversation-list";
import { useApi } from "@/components/providers";
import { Empty, ErrorNotice, Loading } from "@/components/states";
import { usePaged } from "@/lib/use-paged";

export default function Home() {
  const api = useApi();
  const repositories = usePaged("repositories", (cursor, signal) => api.listRepositories(cursor, signal));
  const conversations = usePaged("conversations", (cursor, signal) =>
    api.listConversations(undefined, cursor, signal),
  );
  const labels = new Map(repositories.items?.map((repo) => [repo.id, `${repo.owner}/${repo.name}`]));

  return (
    <main className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-8 px-4 py-8">
      <section className="flex flex-col gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Ask questions about a repository</h1>
        <p className="text-sm text-gray-600">
          Connect a public GitHub repository. DevPilot pins it to a commit and answers with citations
          you can open at the exact lines.
        </p>
        <ConnectForm />
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Repositories</h2>
        {repositories.error && !repositories.items ? (
          <ErrorNotice error={repositories.error} onRetry={repositories.reload} />
        ) : repositories.loading || !repositories.items ? (
          <Loading />
        ) : repositories.items.length === 0 ? (
          <Empty>No repositories yet. Connect one above.</Empty>
        ) : (
          <>
            <ul className="divide-y divide-gray-200 rounded border border-gray-200">
              {repositories.items.map((repo) => (
                <li key={repo.id}>
                  <Link href={`/repositories/${repo.id}`} className="flex flex-col gap-0.5 p-3 hover:bg-gray-50">
                    <span className="text-sm font-medium">
                      {repo.owner}/{repo.name}
                    </span>
                    {repo.description && <span className="truncate text-xs text-gray-500">{repo.description}</span>}
                  </Link>
                </li>
              ))}
            </ul>
            {repositories.hasMore && (
              <button onClick={repositories.loadMore} className="self-start text-sm underline">
                Show more
              </button>
            )}
          </>
        )}
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Recent conversations</h2>
        <ConversationList
          items={conversations.items}
          loading={conversations.loading}
          error={conversations.error}
          hasMore={conversations.hasMore}
          loadingMore={conversations.loadingMore}
          moreError={conversations.moreError}
          onLoadMore={conversations.loadMore}
          repoLabels={labels}
        />
      </section>
    </main>
  );
}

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
    <main className="gutter mx-auto flex w-full max-w-3xl flex-1 flex-col gap-12 py-10 sm:py-14">
      <section className="flex flex-col gap-4">
        <h1 className="text-2xl font-semibold tracking-tight text-balance sm:text-3xl">
          Ask questions about a repository
        </h1>
        <p className="max-w-xl text-muted">
          Connect a public GitHub repository. DevPilot pins it to a commit and answers with citations
          you can open at the exact lines.
        </p>
        <ConnectForm />
      </section>

      <section className="flex flex-col gap-2">
        <h2 className="text-sm font-medium text-muted">Repositories</h2>
        {repositories.error && !repositories.items ? (
          <ErrorNotice error={repositories.error} onRetry={repositories.reload} />
        ) : repositories.loading || !repositories.items ? (
          <Loading />
        ) : repositories.items.length === 0 ? (
          <Empty>No repositories yet. Connect one above.</Empty>
        ) : (
          <>
            <ul className="divide-y divide-line">
              {repositories.items.map((repo) => (
                <li key={repo.id}>
                  <Link
                    href={`/repositories/${repo.id}`}
                    className="-mx-3 flex flex-col gap-1 rounded-lg px-3 py-3 hover:bg-subtle"
                  >
                    <span className="text-sm font-medium wrap-anywhere">
                      {repo.owner}/{repo.name}
                    </span>
                    {repo.description && (
                      <span className="line-clamp-2 text-xs text-muted wrap-anywhere">{repo.description}</span>
                    )}
                  </Link>
                </li>
              ))}
            </ul>
            {repositories.hasMore && (
              <button onClick={repositories.loadMore} className="text-action self-start text-sm">
                Show more
              </button>
            )}
          </>
        )}
      </section>

      <section className="flex flex-col gap-2">
        <h2 className="text-sm font-medium text-muted">Recent conversations</h2>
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

"use client";

import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ConversationList } from "@/components/conversation-list";
import { useApi } from "@/components/providers";
import { ErrorNotice, Loading, NoticeBox } from "@/components/states";
import { describeError } from "@/lib/errors";
import type { RepositoryDetail } from "@/lib/types";
import { useAsync } from "@/lib/use-async";
import { usePaged } from "@/lib/use-paged";

const POLL_MS = 2000;

function SnapshotStatus({ repository, onRetry }: { repository: RepositoryDetail; onRetry: () => void }) {
  const snapshot = repository.latest_snapshot;
  if (!snapshot) return <NoticeBox tone="info" notice={{ title: "Not ingested", message: "No snapshot yet." }} />;
  const sha = snapshot.commit_sha.slice(0, 7);
  if (snapshot.status === "failed") {
    return (
      <NoticeBox
        notice={{ title: `Ingestion of ${sha} failed`, message: snapshot.error ?? "Unknown error." }}
        action={{ label: "Retry", onClick: onRetry }}
      />
    );
  }
  if (snapshot.status !== "ready") {
    return (
      <p role="status" className="flex items-baseline gap-2 text-sm text-muted">
        <span aria-hidden className="size-2 shrink-0 rounded-full bg-warn motion-safe:animate-pulse" />
        <span className="min-w-0 wrap-anywhere">
          {snapshot.status === "pending" ? "Queued" : "Reading files"} at <code>{sha}</code>… this takes a few seconds.
        </span>
      </p>
    );
  }
  return (
    <p className="flex items-baseline gap-2 text-sm text-muted">
      <span aria-hidden className="size-2 shrink-0 rounded-full bg-ok" />
      <span className="min-w-0 wrap-anywhere">
        Ready at <code>{sha}</code> ({snapshot.ref}), {snapshot.file_count} files indexed.
      </span>
    </p>
  );
}

export default function RepositoryPage() {
  const { id } = useParams<{ id: string }>();
  const api = useApi();
  const router = useRouter();
  const repository = useAsync(`repository:${id}`, (signal) => api.getRepository(id, signal));
  const conversations = usePaged(`repository-conversations:${id}`, (cursor, signal) =>
    api.listConversations(id, cursor, signal),
  );
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<unknown>(null);

  const status = repository.data?.latest_snapshot?.status;
  const settling = status === "pending" || status === "ingesting";
  const { reload } = repository;
  useEffect(() => {
    if (!settling) return;
    const timer = setInterval(reload, POLL_MS);
    return () => clearInterval(timer);
  }, [settling, reload]);

  async function retry() {
    if (!repository.data) return;
    try {
      await api.connectRepository(repository.data.html_url, repository.data.latest_snapshot?.ref);
      reload();
    } catch (caught) {
      setStartError(caught);
    }
  }

  async function startConversation() {
    setStarting(true);
    setStartError(null);
    try {
      const conversation = await api.createConversation(id);
      router.push(`/conversations/${conversation.id}`);
    } catch (caught) {
      setStartError(caught);
      setStarting(false);
    }
  }

  if (repository.error && !repository.data) {
    return (
      <main className="gutter mx-auto w-full max-w-3xl flex-1 py-10">
        <ErrorNotice error={repository.error} onRetry={reload} />
      </main>
    );
  }
  if (!repository.data) {
    return (
      <main className="gutter mx-auto w-full max-w-3xl flex-1 py-10">
        <Loading />
      </main>
    );
  }

  const data = repository.data;
  return (
    <main className="gutter mx-auto flex w-full max-w-3xl flex-1 flex-col gap-8 py-10 sm:py-14">
      <header className="flex flex-col gap-2 wrap-anywhere">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
          {data.owner}/{data.name}
        </h1>
        {data.description && <p className="max-w-xl text-muted">{data.description}</p>}
        <a href={data.html_url} target="_blank" rel="noopener noreferrer" className="text-action self-start text-sm">
          View on GitHub
        </a>
      </header>

      <div className="flex flex-col gap-4">
        <SnapshotStatus repository={data} onRetry={retry} />
        {startError ? <NoticeBox notice={describeError(startError)} /> : null}
        <button
          onClick={startConversation}
          disabled={status !== "ready" || starting}
          className="btn btn-primary w-full sm:w-auto sm:self-start"
        >
          {starting ? "Starting…" : "New conversation"}
        </button>
      </div>

      <section className="flex flex-col gap-2">
        <h2 className="text-sm font-medium text-muted">Conversations</h2>
        <ConversationList
          items={conversations.items}
          loading={conversations.loading}
          error={conversations.error}
          hasMore={conversations.hasMore}
          loadingMore={conversations.loadingMore}
          moreError={conversations.moreError}
          onLoadMore={conversations.loadMore}
        />
      </section>
    </main>
  );
}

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
      <p role="status" className="text-sm text-gray-600">
        {snapshot.status === "pending" ? "Queued" : "Reading files"} at <code>{sha}</code>… this takes a few seconds.
      </p>
    );
  }
  return (
    <p className="text-sm text-gray-600">
      Ready at <code>{sha}</code> ({snapshot.ref}), {snapshot.file_count} files indexed.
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
      <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-8">
        <ErrorNotice error={repository.error} onRetry={reload} />
      </main>
    );
  }
  if (!repository.data) {
    return (
      <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-8">
        <Loading />
      </main>
    );
  }

  const data = repository.data;
  return (
    <main className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-6 px-4 py-8">
      <header className="flex flex-col gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          {data.owner}/{data.name}
        </h1>
        {data.description && <p className="text-sm text-gray-600">{data.description}</p>}
        <a href={data.html_url} target="_blank" rel="noopener noreferrer" className="self-start text-sm underline">
          View on GitHub
        </a>
      </header>

      <SnapshotStatus repository={data} onRetry={retry} />
      {startError ? <NoticeBox notice={describeError(startError)} /> : null}

      <div>
        <button
          onClick={startConversation}
          disabled={status !== "ready" || starting}
          className="rounded bg-gray-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
        >
          {starting ? "Starting…" : "New conversation"}
        </button>
      </div>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Conversations</h2>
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

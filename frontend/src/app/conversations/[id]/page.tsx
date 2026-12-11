"use client";

import { useParams } from "next/navigation";
import { Chat } from "@/components/chat";
import { useApi } from "@/components/providers";
import { ErrorNotice, Loading } from "@/components/states";
import { useAsync } from "@/lib/use-async";

export default function ConversationPage() {
  const { id } = useParams<{ id: string }>();
  const api = useApi();
  const conversation = useAsync(`conversation:${id}`, (signal) => api.getConversation(id, signal));

  if (conversation.data) return <Chat key={conversation.data.id} conversation={conversation.data} />;
  return (
    <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-8">
      {conversation.error ? <ErrorNotice error={conversation.error} onRetry={conversation.reload} /> : <Loading />}
    </main>
  );
}

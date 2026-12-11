"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { describeError, describeRunFailure } from "@/lib/errors";
import {
  applyEvent,
  followRun,
  isActive,
  newRunView,
  viewFromRun,
  type RunEvent,
  type RunView,
} from "@/lib/run-events";
import type { ConversationDetail, Message } from "@/lib/types";
import { useAsync } from "@/lib/use-async";
import { Citations } from "./citations";
import { Markdown } from "./markdown";
import { useApi } from "./providers";
import { ErrorNotice, Loading, NoticeBox } from "./states";
import { Timeline } from "./timeline";

const EXAMPLES = [
  "Give me an overview of how this repository is organised.",
  "Where is the main entry point?",
  "How are the tests structured?",
];

function initialRuns(conversation: ConversationDetail): { views: Record<string, RunView>; current: string | null } {
  const run = conversation.latest_run;
  if (!run) return { views: {}, current: null };
  const last = conversation.messages.at(-1);
  if (!isActive(run.status) && last?.role !== "user") return { views: {}, current: null };
  const view: RunView = {
    ...newRunView(run.id, run.status),
    error: isActive(run.status) ? null : { code: run.error_code, message: run.error_message },
  };
  return { views: { [run.id]: view }, current: run.id };
}

function LoadedSteps({ runId }: { runId: string }) {
  const api = useApi();
  const run = useAsync(`run:${runId}`, (signal) => api.getRun(runId, signal));
  if (run.error && !run.data) return <ErrorNotice error={run.error} onRetry={run.reload} />;
  if (!run.data) return <Loading />;
  return <Timeline view={viewFromRun(run.data)} />;
}

function Steps({ message, views }: { message: Message; views: Record<string, RunView> }) {
  const [open, setOpen] = useState(false);
  if (!message.run_id) return null;
  const view = views[message.run_id];
  return (
    <details className="mt-3 text-xs text-gray-600" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer select-none">
        Steps{view ? ` · ${view.tools.length} tool call${view.tools.length === 1 ? "" : "s"}` : ""}
      </summary>
      <div className="mt-2 rounded border border-gray-200 p-3">
        {view ? <Timeline view={view} /> : open ? <LoadedSteps runId={message.run_id} /> : null}
      </div>
    </details>
  );
}

export function Chat({ conversation }: { conversation: ConversationDetail }) {
  const api = useApi();
  const repository = useAsync(`repository:${conversation.repository_id}`, (signal) =>
    api.getRepository(conversation.repository_id, signal),
  );
  const [messages, setMessages] = useState<Message[]>(conversation.messages);
  const [initial] = useState(() => initialRuns(conversation));
  const [views, setViews] = useState(initial.views);
  const [currentRunId, setCurrentRunId] = useState(initial.current);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const [streamError, setStreamError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const [cancelling, setCancelling] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);

  const current = currentRunId ? views[currentRunId] : undefined;
  const active = current !== undefined && isActive(current.status);

  useEffect(() => {
    if (!currentRunId || !active) return;
    const runId = currentRunId;
    const controller = new AbortController();

    function onEvent(event: RunEvent) {
      setViews((previous) => ({ ...previous, [runId]: applyEvent(previous[runId] ?? newRunView(runId), event) }));
      if (event.type === "answer.completed") {
        const { message_id, content, citations } = event.data as {
          message_id: string;
          content: string;
          citations: Message["citations"];
        };
        const answer: Message = {
          id: message_id,
          role: "assistant",
          content,
          run_id: runId,
          citations,
          created_at: new Date().toISOString(),
        };
        setMessages((previous) => (previous.some((m) => m.id === answer.id) ? previous : [...previous, answer]));
      }
    }

    followRun({ open: (last, signal) => api.openEvents(runId, last, signal), onEvent, signal: controller.signal }).catch(
      (error: unknown) => setStreamError(error),
    );
    return () => controller.abort();
  }, [api, currentRunId, active, attempt]);

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: "end" });
  }, [messages.length, current?.answer.length, current?.tools.length]);

  async function send(content: string) {
    setSending(true);
    setSubmitError(null);
    setStreamError(null);
    try {
      const { message, run } = await api.submitMessage(conversation.id, content, crypto.randomUUID());
      setMessages((previous) => (previous.some((m) => m.id === message.id) ? previous : [...previous, message]));
      setViews((previous) => ({ ...previous, [run.id]: previous[run.id] ?? newRunView(run.id, run.status) }));
      setCurrentRunId(run.id);
      setInput("");
    } catch (error) {
      setSubmitError(error);
    } finally {
      setSending(false);
    }
  }

  async function cancel() {
    if (!currentRunId) return;
    setCancelling(true);
    try {
      await api.cancelRun(currentRunId);
      setViews((previous) => {
        const view = previous[currentRunId];
        if (!view || !isActive(view.status)) return previous;
        return { ...previous, [currentRunId]: { ...view, status: "cancelled", error: { code: "cancelled", message: null } } };
      });
    } catch (error) {
      if (!(error instanceof Error && error.message.includes("finished"))) setSubmitError(error);
    } finally {
      setCancelling(false);
    }
  }

  const repo = repository.data ?? null;
  const failed = current && !isActive(current.status) && current.status !== "succeeded";
  const streaming = active && current.answer;
  const canSend = !active && !sending && input.trim().length > 0;

  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-4 px-4 py-6">
      <header className="flex flex-col gap-1">
        <h1 className="truncate text-lg font-semibold">{conversation.title ?? messages.find((m) => m.role === "user")?.content ?? "New conversation"}</h1>
        <p className="text-xs text-gray-500">
          {repo ? (
            <Link href={`/repositories/${repo.id}`} className="underline">
              {repo.owner}/{repo.name}
            </Link>
          ) : (
            "Repository"
          )}{" "}
          at <code>{conversation.commit_sha.slice(0, 7)}</code>
        </p>
      </header>

      <div className="flex flex-1 flex-col gap-4" aria-live="polite">
        {messages.length === 0 && !active && (
          <div className="flex flex-col gap-2 rounded border border-dashed border-gray-300 p-4">
            <p className="text-sm text-gray-600">Ask anything about this repository. For example:</p>
            <div className="flex flex-wrap gap-2">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  onClick={() => setInput(example)}
                  className="rounded border border-gray-300 px-2 py-1 text-left text-xs hover:bg-gray-50"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((message) =>
          message.role === "user" ? (
            <div key={message.id} className="self-end max-w-[85%] rounded-lg bg-gray-900 px-3 py-2 text-sm whitespace-pre-wrap text-white">
              {message.content}
            </div>
          ) : (
            <article key={message.id} className="rounded-lg border border-gray-200 p-3">
              <Markdown>{message.content}</Markdown>
              <Citations citations={message.citations ?? []} repo={repo} />
              <Steps message={message} views={views} />
            </article>
          ),
        )}

        {active && current && (
          <section aria-label="Answering" className="flex flex-col gap-3 rounded-lg border border-blue-200 bg-blue-50/40 p-3">
            <Timeline view={current} />
            {streaming && <Markdown>{current.answer}</Markdown>}
          </section>
        )}

        {failed && current && (
          <NoticeBox
            tone={current.status === "cancelled" ? "info" : "error"}
            notice={describeRunFailure(current.status, current.error?.code ?? null)}
          />
        )}
        {streamError ? (
          <NoticeBox
            notice={describeError(streamError)}
            action={{
              label: "Reconnect",
              onClick: () => {
                setStreamError(null);
                setAttempt((value) => value + 1);
              },
            }}
          />
        ) : null}
        <div ref={bottom} />
      </div>

      {submitError ? <ErrorNotice error={submitError} /> : null}

      <form
        className="sticky bottom-0 flex flex-col gap-2 bg-white pt-2 pb-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (canSend) void send(input.trim());
        }}
      >
        <textarea
          aria-label="Your question"
          rows={2}
          maxLength={4000}
          value={input}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              if (canSend) void send(input.trim());
            }
          }}
          placeholder={active ? "Waiting for the answer…" : "Ask about this repository"}
          disabled={active}
          className="resize-none rounded border border-gray-300 px-3 py-2 text-sm disabled:bg-gray-50"
        />
        <div className="flex justify-end gap-2">
          {active && (
            <button
              type="button"
              onClick={cancel}
              disabled={cancelling}
              className="rounded border border-gray-300 px-4 py-2 text-sm font-medium disabled:opacity-50"
            >
              {cancelling ? "Cancelling…" : "Cancel"}
            </button>
          )}
          <button
            type="submit"
            disabled={!canSend}
            className="rounded bg-gray-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
          >
            {sending ? "Sending…" : "Ask"}
          </button>
        </div>
      </form>
    </main>
  );
}

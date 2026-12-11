"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { describeError } from "@/lib/errors";
import { useApi } from "./providers";
import { NoticeBox } from "./states";

export function ConnectForm() {
  const api = useApi();
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { repository } = await api.connectRepository(url.trim(), ref.trim() || undefined);
      router.push(`/repositories/${repository.id}`);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <div className="flex flex-col gap-2 sm:flex-row">
        <input
          aria-label="GitHub repository URL"
          placeholder="https://github.com/owner/name"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          className="min-w-0 flex-1 rounded border border-gray-300 px-3 py-2 text-sm"
        />
        <input
          aria-label="Branch, tag or commit (optional)"
          placeholder="branch, tag or SHA (optional)"
          value={ref}
          onChange={(event) => setRef(event.target.value)}
          className="rounded border border-gray-300 px-3 py-2 text-sm sm:w-56"
        />
        <button
          type="submit"
          disabled={busy || !url.trim()}
          className="rounded bg-gray-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
        >
          {busy ? "Connecting…" : "Connect"}
        </button>
      </div>
      {error ? <NoticeBox notice={describeError(error)} /> : null}
    </form>
  );
}

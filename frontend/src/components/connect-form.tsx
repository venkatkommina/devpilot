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
          inputMode="url"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          className="field min-w-0 sm:flex-1"
        />
        <input
          aria-label="Branch, tag or commit (optional)"
          placeholder="branch, tag or SHA (optional)"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          value={ref}
          onChange={(event) => setRef(event.target.value)}
          className="field min-w-0 sm:w-64"
        />
        <button type="submit" disabled={busy || !url.trim()} className="btn btn-primary">
          {busy ? "Connecting…" : "Connect"}
        </button>
      </div>
      {error ? <NoticeBox notice={describeError(error)} /> : null}
    </form>
  );
}

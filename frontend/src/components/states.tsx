import { describeError, type Notice } from "@/lib/errors";

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" className="text-sm text-muted">
      {label}
    </p>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="py-4 text-sm text-muted">{children}</p>;
}

export function NoticeBox({
  notice,
  tone = "error",
  action,
}: {
  notice: Notice;
  tone?: "error" | "info";
  action?: { label: string; onClick: () => void };
}) {
  const colors = tone === "error" ? "bg-bad-soft text-bad" : "bg-subtle text-ink";
  return (
    <div role="alert" className={`flex flex-wrap items-center justify-between gap-3 rounded-lg p-4 text-sm ${colors}`}>
      <div className="min-w-0 flex-1 basis-48 wrap-anywhere">
        <p className="font-medium">{notice.title}</p>
        <p>{notice.message}</p>
      </div>
      {action && (
        <button onClick={action.onClick} className="btn shrink-0 border border-current">
          {action.label}
        </button>
      )}
    </div>
  );
}

export function ErrorNotice({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return <NoticeBox notice={describeError(error)} action={onRetry && { label: "Retry", onClick: onRetry }} />;
}

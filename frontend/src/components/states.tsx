import { describeError, type Notice } from "@/lib/errors";

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" className="text-sm text-gray-500">
      {label}
    </p>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded border border-dashed border-gray-300 p-4 text-sm text-gray-500">{children}</p>;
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
  const colors =
    tone === "error" ? "border-red-200 bg-red-50 text-red-900" : "border-gray-200 bg-gray-50 text-gray-800";
  return (
    <div role="alert" className={`flex items-start justify-between gap-3 rounded border p-3 text-sm ${colors}`}>
      <div>
        <p className="font-medium">{notice.title}</p>
        <p>{notice.message}</p>
      </div>
      {action && (
        <button onClick={action.onClick} className="shrink-0 rounded border border-current px-2 py-1 text-xs font-medium">
          {action.label}
        </button>
      )}
    </div>
  );
}

export function ErrorNotice({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return <NoticeBox notice={describeError(error)} action={onRetry && { label: "Retry", onClick: onRetry }} />;
}

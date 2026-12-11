import type { RunView, ToolStep } from "@/lib/run-events";
import { isActive } from "@/lib/run-events";

function shortArguments(args: unknown): string {
  if (args === null || args === undefined) return "";
  const text = JSON.stringify(args);
  return text.length > 90 ? `${text.slice(0, 87)}…` : text;
}

function Step({ step }: { step: ToolStep }) {
  const icon =
    step.status === "running" ? (
      <span aria-label="running" className="inline-block h-2 w-2 animate-pulse rounded-full bg-blue-500" />
    ) : step.status === "succeeded" ? (
      <span aria-label="succeeded" className="text-green-700">✓</span>
    ) : (
      <span aria-label="failed" className="text-red-700">✗</span>
    );
  return (
    <li className="flex gap-2 py-1">
      <span className="mt-1.5 flex w-3 shrink-0 justify-center text-xs">{icon}</span>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-2">
          <span className="font-mono text-xs font-medium">{step.name}</span>
          {step.latencyMs !== null && <span className="text-xs text-gray-500">{step.latencyMs} ms</span>}
        </div>
        {shortArguments(step.arguments) && (
          <div className="truncate font-mono text-xs text-gray-500">{shortArguments(step.arguments)}</div>
        )}
        {step.summary && <div className="text-xs text-gray-600">{step.summary}</div>}
        {step.error && <div className="text-xs text-red-700">{step.error}</div>}
      </div>
    </li>
  );
}

export function Timeline({ view }: { view: RunView }) {
  const active = isActive(view.status);
  return (
    <div className="flex flex-col gap-2 text-sm">
      {view.plan.length > 0 && (
        <div>
          <h4 className="text-xs font-medium tracking-wide text-gray-500 uppercase">Plan</h4>
          <ol className="list-decimal pl-5 text-xs text-gray-700">
            {view.plan.map((step, index) => (
              <li key={index}>{step}</li>
            ))}
          </ol>
        </div>
      )}
      {view.tools.length > 0 && (
        <ul aria-label="Tool calls" className="divide-y divide-gray-100">
          {view.tools.map((step) => (
            <Step key={step.id} step={step} />
          ))}
        </ul>
      )}
      {active && view.tools.length === 0 && view.plan.length === 0 && (
        <p className="text-xs text-gray-500">{view.status === "queued" ? "Queued…" : "Starting…"}</p>
      )}
    </div>
  );
}

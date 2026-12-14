import { citationLabel, citationUrl } from "@/lib/citations";
import type { Citation } from "@/lib/types";

export function Citations({
  citations,
  repo,
}: {
  citations: Citation[];
  repo: { owner: string; name: string } | null;
}) {
  if (citations.length === 0) return null;
  const hasUnverified = citations.some((citation) => !citation.verified);
  return (
    <div className="mt-4 flex flex-col gap-2">
      <h4 className="text-xs font-medium tracking-wide text-muted uppercase">Sources</h4>
      <ul className="flex flex-wrap gap-2">
        {citations.map((citation) => {
          const label = citationLabel(citation);
          const style = citation.verified
            ? "border-ok/40 bg-ok-soft text-ok"
            : "border-dashed border-warn bg-warn-soft text-warn";
          const content = (
            <>
              <span aria-hidden>{citation.verified ? "✓" : "⚠"}</span>
              <span className="min-w-0 font-mono wrap-anywhere">{label}</span>
              <span className="font-sans font-medium">{citation.verified ? "verified" : "unverified"}</span>
            </>
          );
          return (
            <li key={`${citation.path}:${citation.start_line}-${citation.end_line}`} className="flex min-w-0 max-w-full">
              {repo ? (
                <a
                  href={citationUrl(repo.owner, repo.name, citation)}
                  target="_blank"
                  rel="noopener noreferrer"
                  title={
                    citation.verified
                      ? "The agent read these lines during this run. Open on GitHub."
                      : "The agent did not read these lines during this run. Check them on GitHub."
                  }
                  className={`flex min-h-11 min-w-0 items-center gap-1.5 rounded-lg border px-3 py-1 text-xs hover:underline ${style}`}
                >
                  {content}
                </a>
              ) : (
                <span className={`flex min-h-11 min-w-0 items-center gap-1.5 rounded-lg border px-3 py-1 text-xs ${style}`}>
                  {content}
                </span>
              )}
            </li>
          );
        })}
      </ul>
      {hasUnverified && (
        <p className="text-xs text-warn">
          Unverified sources point at lines the agent did not read in this run. Treat the claim they
          support with caution.
        </p>
      )}
    </div>
  );
}

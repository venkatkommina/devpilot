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
    <div className="mt-3 flex flex-col gap-2">
      <h4 className="text-xs font-medium tracking-wide text-gray-500 uppercase">Sources</h4>
      <ul className="flex flex-wrap gap-2">
        {citations.map((citation) => {
          const label = citationLabel(citation);
          const style = citation.verified
            ? "border-green-300 bg-green-50 text-green-900"
            : "border-dashed border-amber-500 bg-amber-50 text-amber-900";
          const content = (
            <>
              <span aria-hidden>{citation.verified ? "✓" : "⚠"}</span>
              <span className="font-mono">{label}</span>
              <span className="font-sans font-medium">{citation.verified ? "verified" : "unverified"}</span>
            </>
          );
          return (
            <li key={`${citation.path}:${citation.start_line}-${citation.end_line}`}>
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
                  className={`flex items-center gap-1.5 rounded border px-2 py-1 text-xs ${style}`}
                >
                  {content}
                </a>
              ) : (
                <span className={`flex items-center gap-1.5 rounded border px-2 py-1 text-xs ${style}`}>{content}</span>
              )}
            </li>
          );
        })}
      </ul>
      {hasUnverified && (
        <p className="text-xs text-amber-800">
          Unverified sources point at lines the agent did not read in this run. Treat the claim they
          support with caution.
        </p>
      )}
    </div>
  );
}

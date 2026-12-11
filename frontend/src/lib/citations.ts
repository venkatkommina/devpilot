import type { Citation } from "./types";

const GITHUB = "https://github.com";

export function citationUrl(owner: string, name: string, citation: Citation): string {
  const path = citation.path.split("/").map(encodeURIComponent).join("/");
  const { start_line: start, end_line: end } = citation;
  const lines = end > start ? `#L${start}-L${end}` : `#L${start}`;
  return `${GITHUB}/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/blob/${encodeURIComponent(citation.commit_sha)}/${path}${lines}`;
}

export function citationLabel(citation: Citation): string {
  const { start_line: start, end_line: end } = citation;
  return `${citation.path}:${end > start ? `${start}-${end}` : start}`;
}

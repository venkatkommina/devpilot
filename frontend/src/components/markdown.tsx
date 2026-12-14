import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

// Answers can quote untrusted repository text. Raw HTML is never parsed (no rehype-raw), only
// http(s) and mailto links are kept, and images are not fetched.
const ALLOWED_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

export function safeUrl(value: string): string {
  try {
    return ALLOWED_PROTOCOLS.has(new URL(value).protocol) ? value : "";
  } catch {
    return "";
  }
}

const components: Components = {
  a({ href, children }) {
    if (!href) return <span>{children}</span>;
    return (
      <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-accent underline underline-offset-2 wrap-anywhere">
        {children}
      </a>
    );
  },
  img({ alt }) {
    return <span className="text-muted">[image{alt ? `: ${alt}` : ""}]</span>;
  },
  p: ({ children }) => <p className="my-2 leading-relaxed">{children}</p>,
  ul: ({ children }) => <ul className="my-2 list-disc pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="my-2 list-decimal pl-5">{children}</ol>,
  h1: ({ children }) => <h3 className="mt-4 mb-1 text-base font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-4 mb-1 text-base font-semibold">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-3 mb-1 text-sm font-semibold">{children}</h4>,
  pre: ({ children }) => (
    <pre className="my-3 max-w-full overflow-x-auto rounded-lg border border-line bg-surface p-3 text-xs leading-relaxed [&_code]:bg-transparent [&_code]:p-0 [&_code]:text-[1em]">
      {children}
    </pre>
  ),
  code: ({ children, className }) => (
    <code className={`${className ?? ""} rounded bg-subtle px-1 py-0.5 text-[0.85em]`}>{children}</code>
  ),
  table: ({ children }) => (
    <div className="my-3 max-w-full overflow-x-auto">
      <table className="text-sm">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border-b border-line-strong px-3 py-1.5 text-left font-medium">{children}</th>,
  td: ({ children }) => <td className="border-b border-line px-3 py-1.5">{children}</td>,
  blockquote: ({ children }) => (
    <blockquote className="my-2 border-l-2 border-line-strong pl-3 text-muted">{children}</blockquote>
  ),
};

export function Markdown({ children }: { children: string }) {
  return (
    <div className="min-w-0 text-[0.9375rem] leading-relaxed break-words">
      <ReactMarkdown remarkPlugins={[remarkGfm]} urlTransform={safeUrl} components={components}>
        {children}
      </ReactMarkdown>
    </div>
  );
}

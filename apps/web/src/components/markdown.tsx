import { isValidElement, useMemo, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Citation } from "@/lib/types";
import { sourceMeta } from "@/lib/utils";
import { SimpleTooltip } from "@/components/ui/tooltip";

/**
 * Turns inline citation markers like [1] or [1, 2] outside of code blocks/inline code
 * into special markdown links [1](#cite-1) so react-markdown renders them as interactive pills.
 */
function linkifyCitations(raw: string, citationCount: number): string {
  if (citationCount <= 0) return raw;
  // Split on fenced code blocks and inline code so we never alter code
  const segments = raw.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  return segments
    .map((segment, idx) => {
      if (idx % 2 === 1) return segment;
      return segment.replace(/\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g, (match, group: string) => {
        const nums = group
          .split(",")
          .map((s) => Number(s.trim()))
          .filter((n) => Number.isInteger(n) && n >= 1 && n <= citationCount);
        if (nums.length === 0) return match;
        return nums.map((n) => `[${n}](#cite-${n})`).join(" ");
      });
    })
    .join("");
}

function extractText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractText(node.props.children);
  }
  return "";
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);

  const language = (() => {
    if (isValidElement<{ className?: string }>(children)) {
      const cls = children.props.className || "";
      const match = /language-([\w-]+)/.exec(cls);
      return match ? match[1] : "";
    }
    return "";
  })();

  const handleCopy = () => {
    const code = extractText(children).replace(/\n$/, "");
    void navigator.clipboard.writeText(code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };

  return (
    <div className="group/code relative my-2 overflow-hidden rounded-xl border border-border bg-muted/70">
      <div className="flex items-center justify-between border-b border-border/70 bg-muted/90 px-3 py-1.5 text-xs text-muted-foreground">
        <span className="font-mono">{language || "code"}</span>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-background hover:text-foreground"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-success" />
              <span className="text-success">Đã chép</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              <span>Sao chép</span>
            </>
          )}
        </button>
      </div>
      <pre className="!my-0 !rounded-none !border-0 !bg-transparent p-3.5 overflow-x-auto">
        {children}
      </pre>
    </div>
  );
}

export function MarkdownContent({
  content,
  citations,
  onSelectCitation,
}: {
  content: string;
  citations?: Citation[];
  onSelectCitation?: (citation: Citation) => void;
}) {
  const processed = useMemo(
    () => linkifyCitations(content, citations?.length ?? 0),
    [content, citations?.length],
  );

  return (
    <div className="md-prose">
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={{
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
          a: ({ href, children, ...props }) => {
            if (href?.startsWith("#cite-") && citations && onSelectCitation) {
              const num = Number(href.slice(6));
              const citation = citations[num - 1];
              if (citation) {
                const meta = sourceMeta(citation.page, citation.page_end, citation.headings);
                const tip = meta ? `${citation.title} · ${meta}` : citation.title;
                return (
                  <SimpleTooltip label={tip}>
                    <button
                      type="button"
                      onClick={() => onSelectCitation(citation)}
                      className="mx-0.5 inline-flex h-5 min-w-5 -translate-y-0.5 cursor-pointer items-center justify-center rounded-md bg-primary-soft px-1.5 font-mono text-xs font-semibold text-primary-soft-foreground no-underline transition-colors hover:bg-primary hover:text-primary-foreground"
                    >
                      {num}
                    </button>
                  </SimpleTooltip>
                );
              }
            }
            return (
              <a href={href} target="_blank" rel="noopener noreferrer" {...props}>
                {children}
              </a>
            );
          },
        }}
      >
        {processed}
      </Markdown>
    </div>
  );
}

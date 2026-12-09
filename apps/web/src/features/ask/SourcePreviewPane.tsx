import { useEffect, useState } from "react";
import { ArrowUpRight, BookOpen, Eye, FileText, Quote, X } from "lucide-react";
import { openSource, source } from "@/lib/api";
import type { SourceSelection } from "@/lib/types";
import { cn, errorMessage, formatRelevance, relevancePercent, sourceMeta } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorAlert, Spinner } from "@/components/ui/empty";

export function SourcePreviewPane({
  selection,
  onClose,
  embedded = false,
  hideHeader = false,
}: {
  selection: SourceSelection;
  onClose: () => void;
  embedded?: boolean;
  hideHeader?: boolean;
}) {
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [textPreview, setTextPreview] = useState<string | null>(null);

  useEffect(() => {
    setPreviewError("");
    setTextPreview(null);
    setPdfUrl((old) => {
      if (old) URL.revokeObjectURL(old);
      return null;
    });
  }, [selection.url, selection.page, selection.quote]);

  useEffect(() => {
    return () => {
      if (pdfUrl) URL.revokeObjectURL(pdfUrl);
    };
  }, [pdfUrl]);

  async function loadInlinePreview() {
    setLoadingPreview(true);
    setPreviewError("");
    try {
      const blob = await source(selection.url);
      if (blob.type === "application/pdf") {
        const objectUrl = URL.createObjectURL(blob);
        setPdfUrl(selection.page ? `${objectUrl}#page=${selection.page}` : objectUrl);
      } else if (blob.type.startsWith("text/") || blob.type === "application/json") {
        const text = await blob.text();
        setTextPreview(text.slice(0, 12_000));
      } else {
        await openSource(selection.url, selection.title, selection.page);
      }
    } catch (caught) {
      setPreviewError(errorMessage(caught));
    } finally {
      setLoadingPreview(false);
    }
  }

  const meta = sourceMeta(selection.page, selection.page_end, selection.headings);

  return (
    <aside
      className={cn(
        "flex h-full flex-col overflow-hidden bg-card",
        embedded ? "border-0 rounded-none shadow-none" : "rounded-xl border border-border shadow-xs",
      )}
    >
      {!hideHeader && (
        <div className="flex items-start justify-between gap-3 border-b border-border px-4 py-3.5">
          <div className="flex min-w-0 items-start gap-2.5">
            <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
              <FileText className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h3 className="truncate text-sm font-semibold" title={selection.title}>
                {selection.title}
              </h3>
              {meta && <p className="mt-0.5 truncate text-xs text-muted-foreground">{meta}</p>}
            </div>
          </div>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Đóng xem nguồn" className="h-8 w-8">
            <X className="h-4 w-4" />
          </Button>
        </div>
      )}

      <div className={cn("flex-1 space-y-4 overflow-y-auto", hideHeader ? "p-0" : "p-4")}>
        <div className="flex flex-wrap items-center gap-1.5">
          {selection.page && (
            <Badge variant="default">
              {selection.page_end && selection.page_end !== selection.page
                ? `Trang ${selection.page}–${selection.page_end}`
                : `Trang ${selection.page}`}
            </Badge>
          )}
          {typeof selection.score === "number" && (
            <Badge
              variant={
                relevancePercent(selection.score) >= 70
                  ? "success"
                  : relevancePercent(selection.score) >= 40
                    ? "secondary"
                    : "outline"
              }
              title={`Điểm reranker (logit): ${selection.score.toFixed(2)}`}
            >
              Điểm liên quan: {formatRelevance(selection.score)}
            </Badge>
          )}
        </div>

        {selection.headings && selection.headings.length > 0 && (
          <div className="space-y-1">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
              Vị trí trong tài liệu
            </span>
            <p className="text-xs text-foreground/90">{selection.headings.join(" › ")}</p>
          </div>
        )}

        <div className="space-y-1.5">
          <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
            <Quote className="h-3 w-3" /> Đoạn trích dẫn đối chiếu
          </span>
          <blockquote className="rounded-lg border-l-3 border-primary bg-muted/60 px-3.5 py-3 text-sm leading-relaxed text-foreground whitespace-pre-line">
            {selection.quote}
          </blockquote>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button
            variant="secondary"
            size="sm"
            disabled={loadingPreview}
            onClick={() => void loadInlinePreview()}
          >
            {loadingPreview ? <Spinner className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            Xem trước
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void openSource(selection.url, selection.title, selection.page).catch((e) => setPreviewError(errorMessage(e)))}
          >
            Mở <ArrowUpRight className="h-3.5 w-3.5" />
          </Button>
        </div>

        <ErrorAlert error={previewError} />

        {pdfUrl && (
          <div className="overflow-hidden rounded-lg border border-border">
            <iframe title={selection.title} src={pdfUrl} className="h-[460px] w-full bg-white" />
          </div>
        )}

        {textPreview !== null && (
          <div className="space-y-1.5">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
              <BookOpen className="h-3 w-3" /> Nội dung tệp gốc
            </span>
            <pre className="max-h-[420px] overflow-auto rounded-lg border border-border bg-muted/40 p-3 text-xs leading-relaxed whitespace-pre-wrap">
              {textPreview}
            </pre>
          </div>
        )}
      </div>
    </aside>
  );
}

import { BookOpen, FileText, RotateCcw, Search } from "lucide-react";
import type { Hit, SourceSelection } from "@/lib/types";
import { cn, formatRelevance, relevancePercent, sourceMeta } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty";

export function SearchResultsView({
  hits,
  lastQuery,
  activeFilters,
  selectedSource,
  onSelectHit,
  onClearFiltersAndRetry,
}: {
  hits: Hit[] | null;
  lastQuery: string;
  activeFilters: number;
  selectedSource: SourceSelection | null;
  onSelectHit: (hit: Hit) => void;
  onClearFiltersAndRetry: () => void;
}) {
  return (
    <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col px-4 py-6 sm:px-6">
      {hits === null ? (
        <div className="flex flex-1 flex-col items-center justify-center py-10 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary-soft text-primary ring-1 ring-primary/15">
            <Search className="h-5 w-5" />
          </div>
          <h2 className="mt-5 text-xl font-semibold tracking-tight text-foreground sm:text-2xl">
            Tìm kiếm thông tin trong kho tài liệu
          </h2>
          <p className="mt-2 max-w-md text-sm text-muted-foreground">
            Kết hợp tìm kiếm ngữ nghĩa & từ khóa trong phạm vi quyền đọc và bộ lọc metadata bạn chọn để trả về văn bản gốc.
          </p>
        </div>
      ) : hits.length === 0 ? (
        <div className="flex flex-1 items-center justify-center py-10">
          <EmptyState
            icon={<BookOpen className="h-5 w-5" />}
            title="Không có kết quả phù hợp"
            description="Thử mở rộng bộ lọc metadata hoặc kiểm tra lại từ khóa tìm kiếm."
            action={
              activeFilters > 0 && lastQuery ? (
                <Button variant="secondary" size="sm" onClick={onClearFiltersAndRetry}>
                  <RotateCcw className="h-3.5 w-3.5" /> Bỏ bộ lọc & tìm lại
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>
              Tìm thấy <strong className="text-foreground">{hits.length}</strong> đoạn phù hợp cho “{lastQuery}”
            </span>
            <span>Bấm vào đoạn kết quả để xem nguồn gốc</span>
          </div>
          {hits.map((hit, idx) => {
            const active =
              selectedSource?.title === hit.title && selectedSource?.quote === hit.text;
            const meta = sourceMeta(hit.page, hit.page_end, hit.headings);
            return (
              <button
                key={hit.chunk_id}
                type="button"
                onClick={() => onSelectHit(hit)}
                className={cn(
                  "block w-full cursor-pointer rounded-xl border bg-card p-4 text-left transition-colors hover:border-primary/40",
                  active ? "border-primary bg-primary-soft/45 shadow-2xs" : "border-border",
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <FileText className="h-4 w-4 shrink-0 text-primary" />
                    <span className="truncate text-sm font-semibold text-foreground">
                      #{idx + 1} · {hit.title}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {meta && <Badge variant="secondary">{meta}</Badge>}
                    {typeof hit.score === "number" && (
                      <Badge
                        variant={
                          relevancePercent(hit.score) >= 70
                            ? "success"
                            : relevancePercent(hit.score) >= 40
                              ? "secondary"
                              : "outline"
                        }
                        title={`Điểm liên quan ${formatRelevance(hit.score)} (logit: ${hit.score.toFixed(2)})`}
                      >
                        {formatRelevance(hit.score)}
                      </Badge>
                    )}
                  </div>
                </div>
                <p className="mt-2.5 line-clamp-4 text-sm leading-relaxed text-muted-foreground whitespace-pre-line">
                  {hit.text}
                </p>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

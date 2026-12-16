import { useState } from "react";
import {
  Boxes,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  FileText,
  Pencil,
  RefreshCw,
  RotateCcw,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import type { ChatTurn, Citation, FeedbackReason, SourceSelection } from "@/lib/types";
import { cn, sourceMeta } from "@/lib/utils";
import { MarkdownContent } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SimpleTooltip } from "@/components/ui/tooltip";

export const FEEDBACK_REASONS: { value: FeedbackReason; label: string }[] = [
  { value: "wrong_answer", label: "Sai thông tin" },
  { value: "missing_info", label: "Không tìm thấy / Thiếu ý" },
  { value: "bad_citation", label: "Trích dẫn chưa khớp" },
  { value: "incomplete", label: "Trả lời chưa đầy đủ" },
  { value: "other", label: "Khác" },
];

const FEEDBACK_REASON_LABELS: Record<string, string> = Object.fromEntries(
  FEEDBACK_REASONS.map((item) => [item.value, item.label]),
);

export function ChatTurnItem({
  turn,
  index,
  busy,
  activeFilters,
  selectedSource,
  copied,
  hasMessageId,
  feedbackSaving,
  isEditingFeedback,
  feedbackReason,
  feedbackComment,
  onClearFiltersAndRetry,
  onSelectCitation,
  onCopy,
  onRegenerate,
  onEditQuestion,
  onThumbUp,
  onThumbDown,
  onOpenFeedbackEditor,
  onCloseFeedbackEditor,
  onFeedbackReasonChange,
  onFeedbackCommentChange,
  onSubmitFeedback,
}: {
  turn: ChatTurn;
  index: number;
  busy: boolean;
  activeFilters: number;
  selectedSource: SourceSelection | null;
  copied: boolean;
  hasMessageId: boolean;
  feedbackSaving: boolean;
  isEditingFeedback: boolean;
  feedbackReason: FeedbackReason | "";
  feedbackComment: string;
  onClearFiltersAndRetry: (question: string) => void;
  onSelectCitation: (citation: Citation) => void;
  onCopy: () => void;
  onRegenerate: (question: string) => void;
  onEditQuestion: (question: string) => void;
  onThumbUp: () => void;
  onThumbDown: () => void;
  onOpenFeedbackEditor: () => void;
  onCloseFeedbackEditor: () => void;
  onFeedbackReasonChange: (reason: FeedbackReason | "") => void;
  onFeedbackCommentChange: (comment: string) => void;
  onSubmitFeedback: () => void;
}) {
  const [showQuotes, setShowQuotes] = useState(false);

  return (
    <div className="space-y-5">
      {/* User message bubble */}
      <div className="group/user flex items-start justify-end gap-1.5">
        <SimpleTooltip label="Chỉnh sửa & hỏi lại">
          <Button
            variant="ghost"
            size="icon"
            disabled={busy}
            aria-label="Chỉnh sửa câu hỏi"
            onClick={() => onEditQuestion(turn.question)}
            className="mt-1 h-7 w-7 text-muted-foreground opacity-0 transition-opacity hover:text-foreground group-hover/user:opacity-100 focus-visible:opacity-100"
          >
            <Pencil className="h-3.5 w-3.5" />
          </Button>
        </SimpleTooltip>
        <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-muted px-4 py-2.5 text-sm leading-relaxed text-foreground whitespace-pre-wrap sm:max-w-[78%]">
          {turn.question}
        </div>
      </div>

      {/* AI open borderless response */}
      <div className="flex items-start gap-3.5">
        <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary-soft text-primary ring-1 ring-primary/15">
          <Boxes className="h-3.5 w-3.5" strokeWidth={1.9} />
        </div>
        <div className="min-w-0 flex-1 space-y-3">
          {(turn.response.status === "insufficient_evidence" ||
            turn.response.status === "chitchat") && (
            <div className="flex flex-wrap items-center gap-2">
              {turn.response.status === "insufficient_evidence" && (
                <Badge variant="warning">Không đủ bằng chứng trong phạm vi</Badge>
              )}
              {turn.response.status === "chitchat" && <Badge variant="secondary">Tự động</Badge>}
            </div>
          )}

          <MarkdownContent
            content={turn.response.answer}
            citations={turn.response.citations}
            onSelectCitation={onSelectCitation}
          />

          {turn.response.status === "insufficient_evidence" && activeFilters > 0 && !busy && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-muted/45 px-3.5 py-2.5 text-xs text-muted-foreground">
              <span>
                Đang bật {activeFilters} bộ lọc metadata — có thể tài liệu liên quan nằm ngoài phạm vi lọc.
              </span>
              <Button
                variant="secondary"
                size="sm"
                className="h-7 text-xs"
                onClick={() => onClearFiltersAndRetry(turn.question)}
              >
                <RotateCcw className="h-3 w-3" /> Bỏ bộ lọc & hỏi lại
              </Button>
            </div>
          )}

          {/* Compact horizontal citation chips with optional quote drawer */}
          {turn.response.citations.length > 0 && (
            <div className="space-y-2 pt-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-muted-foreground">
                  Nguồn trích dẫn ({turn.response.citations.length})
                </span>
                <button
                  type="button"
                  onClick={() => setShowQuotes((v) => !v)}
                  className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
                >
                  {showQuotes ? (
                    <>
                      Thu gọn <ChevronUp className="h-3.5 w-3.5" />
                    </>
                  ) : (
                    <>
                      Xem đoạn trích <ChevronDown className="h-3.5 w-3.5" />
                    </>
                  )}
                </button>
              </div>

              {!showQuotes ? (
                <div className="flex flex-wrap gap-1.5">
                  {turn.response.citations.map((citation, cIndex) => {
                    const active =
                      selectedSource?.url === citation.url &&
                      selectedSource?.quote === citation.quote;
                    const pageText = citation.page
                      ? citation.page_end && citation.page_end !== citation.page
                        ? `tr.${citation.page}–${citation.page_end}`
                        : `tr.${citation.page}`
                      : "";
                    return (
                      <SimpleTooltip
                        key={`${citation.chunk_id}-${cIndex}-${index}`}
                        label={citation.quote.slice(0, 140) + (citation.quote.length > 140 ? "…" : "")}
                      >
                        <button
                          type="button"
                          onClick={() => onSelectCitation(citation)}
                          className={cn(
                            "inline-flex max-w-[260px] cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors",
                            active
                              ? "border-primary bg-primary-soft text-primary-soft-foreground shadow-2xs"
                              : "border-border bg-card text-foreground hover:border-primary/40 hover:bg-muted/60",
                          )}
                        >
                          <span className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded bg-primary-soft px-1 font-mono text-xs font-semibold text-primary-soft-foreground">
                            {cIndex + 1}
                          </span>
                          <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                          <span className="truncate font-medium">{citation.title}</span>
                          {pageText && (
                            <span className="shrink-0 text-muted-foreground">· {pageText}</span>
                          )}
                        </button>
                      </SimpleTooltip>
                    );
                  })}
                </div>
              ) : (
                <div className="grid gap-2 sm:grid-cols-2">
                  {turn.response.citations.map((citation, cIndex) => {
                    const active =
                      selectedSource?.url === citation.url &&
                      selectedSource?.quote === citation.quote;
                    const meta = sourceMeta(citation.page, citation.page_end, citation.headings);
                    return (
                      <button
                        type="button"
                        key={`${citation.chunk_id}-${cIndex}-${index}`}
                        onClick={() => onSelectCitation(citation)}
                        className={cn(
                          "flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-left transition-colors",
                          active
                            ? "border-primary bg-primary-soft/60 shadow-2xs"
                            : "border-border bg-card/80 hover:border-primary/40 hover:bg-muted/60",
                        )}
                      >
                        <span className="mt-0.5 inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-md bg-primary-soft px-1 text-xs font-semibold text-primary">
                          {cIndex + 1}
                        </span>
                        <span className="min-w-0 flex-1">
                          <strong className="block truncate text-xs font-semibold text-foreground">
                            {citation.title}
                          </strong>
                          {meta && (
                            <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                              {meta}
                            </span>
                          )}
                          <span className="mt-1 line-clamp-2 block text-xs text-muted-foreground">
                            “{citation.quote}”
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* Action bar */}
          <div className="space-y-2 pt-0.5">
            <div className="flex flex-wrap items-center gap-1">
              <SimpleTooltip label="Sao chép câu trả lời và trích dẫn">
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label="Sao chép câu trả lời và trích dẫn"
                  className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                  onClick={onCopy}
                >
                  {copied ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-success" />
                      <span className="text-success">Đã chép</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      <span>Sao chép</span>
                    </>
                  )}
                </Button>
              </SimpleTooltip>

              <SimpleTooltip label="Tạo lại câu trả lời cho câu hỏi này">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  aria-label="Tạo lại câu trả lời"
                  className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                  onClick={() => onRegenerate(turn.question)}
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Tạo lại</span>
                </Button>
              </SimpleTooltip>

              {hasMessageId && (
                <>
                  <SimpleTooltip label="Câu trả lời hữu ích">
                    <Button
                      variant="ghost"
                      size="icon"
                      disabled={feedbackSaving}
                      aria-label="Câu trả lời hữu ích"
                      aria-pressed={turn.feedback?.rating === "up"}
                      className={cn(
                        "h-7 w-7",
                        turn.feedback?.rating === "up"
                          ? "bg-success/12 text-success hover:bg-success/20"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                      onClick={onThumbUp}
                    >
                      <ThumbsUp className="h-3.5 w-3.5" />
                    </Button>
                  </SimpleTooltip>
                  <SimpleTooltip label="Câu trả lời chưa tốt">
                    <Button
                      variant="ghost"
                      size="icon"
                      disabled={feedbackSaving}
                      aria-label="Câu trả lời chưa tốt"
                      aria-pressed={turn.feedback?.rating === "down"}
                      className={cn(
                        "h-7 w-7",
                        turn.feedback?.rating === "down"
                          ? "bg-warning/15 text-warning hover:bg-warning/25"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                      onClick={onThumbDown}
                    >
                      <ThumbsDown className="h-3.5 w-3.5" />
                    </Button>
                  </SimpleTooltip>
                </>
              )}

              {turn.response.citations.length > 0 && !selectedSource && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                  onClick={() => onSelectCitation(turn.response.citations[0])}
                >
                  <FileText className="h-3.5 w-3.5" />
                  Đối chiếu nguồn
                </Button>
              )}

              {turn.feedback?.rating === "down" &&
                !isEditingFeedback &&
                (turn.feedback.reason || turn.feedback.comment) && (
                  <button
                    type="button"
                    onClick={onOpenFeedbackEditor}
                    className="ml-1 cursor-pointer rounded-full border border-border bg-muted/60 px-2.5 py-0.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
                  >
                    Đã góp ý
                    {turn.feedback.reason
                      ? ` · ${FEEDBACK_REASON_LABELS[turn.feedback.reason] || turn.feedback.reason}`
                      : ""}
                  </button>
                )}
            </div>

            {isEditingFeedback && (
              <div className="space-y-2.5 rounded-xl border border-border bg-muted/35 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-foreground">
                    Điều gì chưa ổn với câu trả lời này?
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6 text-muted-foreground"
                    aria-label="Đóng khung góp ý"
                    onClick={onCloseFeedbackEditor}
                  >
                    <X className="h-3.5 w-3.5" />
                  </Button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {FEEDBACK_REASONS.map((item) => {
                    const selected = feedbackReason === item.value;
                    return (
                      <button
                        key={item.value}
                        type="button"
                        onClick={() => onFeedbackReasonChange(selected ? "" : item.value)}
                        className={cn(
                          "cursor-pointer rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                          selected
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border bg-card text-foreground/85 hover:border-primary/40",
                        )}
                      >
                        {item.label}
                      </button>
                    );
                  })}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Input
                    value={feedbackComment}
                    maxLength={500}
                    onChange={(e) => onFeedbackCommentChange(e.target.value)}
                    placeholder="Góp ý chi tiết hơn (không bắt buộc)…"
                    className="h-8 flex-1 text-xs"
                  />
                  <Button
                    type="button"
                    size="sm"
                    className="h-8 text-xs"
                    disabled={feedbackSaving}
                    onClick={onSubmitFeedback}
                  >
                    Gửi góp ý
                  </Button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

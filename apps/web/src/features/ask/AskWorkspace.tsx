import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  ArrowUp,
  BookOpen,
  Boxes,
  CalendarClock,
  Check,
  Copy,
  FileCheck2,
  FileText,
  History,
  MessageSquare,
  PanelLeft,
  Receipt,
  RotateCcw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  SquarePen,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  X,
} from "lucide-react";
import { api, json, streamChat } from "@/lib/api";
import type {
  ChatTurn,
  Citation,
  ConversationSummary,
  DocumentRow,
  Facets,
  FeedbackRating,
  FeedbackReason,
  Hit,
  MessageFeedback,
  QueryFilters,
  SourceSelection,
  StreamStatus,
} from "@/lib/types";
import { cn, errorMessage, formatRelevance, relevancePercent, sourceMeta } from "@/lib/utils";
import { MarkdownContent } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Sheet } from "@/components/ui/sheet";
import { useToast } from "@/components/ui/toast";
import { ActiveFilterPills, countActiveFilters, EMPTY_FILTERS, FilterBar, type FilterState } from "./FilterBar";
import { SourcePreviewPane } from "./SourcePreviewPane";

type StarterPrompt = {
  title: string;
  description: string;
  query: string;
  icon: typeof FileCheck2;
};

const DEFAULT_STARTER_PROMPTS: StarterPrompt[] = [
  {
    title: "Tóm tắt chính sách nội bộ",
    description: "Nắm nhanh quy định, hạn mức và điều kiện áp dụng",
    query: "Tóm tắt các chính sách nội bộ quan trọng đang có hiệu lực trong kho tài liệu.",
    icon: FileCheck2,
  },
  {
    title: "Quy trình thanh toán & hoàn ứng",
    description: "Kiểm tra chứng từ cần thiết và cấp phê duyệt",
    query: "Quy trình đề nghị hoàn ứng chi phí công tác cần những chứng từ và cấp duyệt nào?",
    icon: Receipt,
  },
  {
    title: "Chế độ nghỉ phép & làm việc",
    description: "Tra cứu ngày phép năm và quy định xin nghỉ",
    query: "Chính sách nghỉ phép năm và quy trình đăng ký nghỉ phép hiện hành là gì?",
    icon: CalendarClock,
  },
  {
    title: "Quy định bảo mật & phân quyền",
    description: "Nguyên tắc truy cập hệ thống và dữ liệu nội bộ",
    query: "Các nguyên tắc bảo mật thông tin và cấp quyền truy cập hệ thống nội bộ gồm những gì?",
    icon: ShieldCheck,
  },
];

const FEEDBACK_REASONS: { value: FeedbackReason; label: string }[] = [
  { value: "wrong_answer", label: "Sai thông tin" },
  { value: "missing_info", label: "Không tìm thấy / Thiếu ý" },
  { value: "bad_citation", label: "Trích dẫn chưa khớp" },
  { value: "incomplete", label: "Trả lời chưa đầy đủ" },
  { value: "other", label: "Khác" },
];

const FEEDBACK_REASON_LABELS: Record<string, string> = Object.fromEntries(
  FEEDBACK_REASONS.map((item) => [item.value, item.label]),
);

function toApiFilters(state: FilterState): QueryFilters | undefined {
  const filters: QueryFilters = {};
  if (state.documentIds.length) filters.document_ids = state.documentIds;
  if (state.categories.length) filters.categories = state.categories;
  if (state.tags.length) {
    filters.tags = state.tags;
    filters.tags_match = state.tagsMatch;
  }
  if (state.departments.length) filters.departments = state.departments;
  if (state.sourceIds.length) filters.source_ids = state.sourceIds;
  if (state.mediaTypes.length) filters.media_types = state.mediaTypes;
  if (state.effectiveFrom) filters.effective_from = state.effectiveFrom;
  if (state.effectiveTo) filters.effective_to = state.effectiveTo;
  return Object.keys(filters).length ? filters : undefined;
}

function formatRelativeTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const diffMs = Date.now() - date.getTime();
  const diffMin = Math.floor(diffMs / 60_000);
  if (diffMin < 1) return "Vừa xong";
  if (diffMin < 60) return `${diffMin} phút trước`;
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) return `${diffHour} giờ trước`;
  const diffDay = Math.floor(diffHour / 24);
  if (diffDay < 7) return `${diffDay} ngày trước`;
  return date.toLocaleDateString("vi-VN");
}

export function AskWorkspace({
  resetSignal,
  isActive = true,
}: {
  resetSignal?: number;
  isActive?: boolean;
}) {
  const [mode, setMode] = useState<"chat" | "search">("chat");
  const [query, setQuery] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [streamStatus, setStreamStatus] = useState<StreamStatus | null>(null);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [lastQuery, setLastQuery] = useState("");
  const [lastFailedQuery, setLastFailedQuery] = useState<string | null>(null);

  const [showFilters, setShowFilters] = useState(false);
  const [showDesktopHistory, setShowDesktopHistory] = useState(false);
  const [showMobileHistory, setShowMobileHistory] = useState(false);
  const [historySearch, setHistorySearch] = useState("");
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [filterState, setFilterState] = useState<FilterState>(EMPTY_FILTERS);
  const [docs, setDocs] = useState<DocumentRow[]>([]);
  const [facets, setFacets] = useState<Facets>({
    categories: [],
    tags: [],
    departments: [],
    source_ids: [],
    media_types: [],
  });
  const [selectedSource, setSelectedSource] = useState<SourceSelection | null>(null);
  const [copiedTurnIndex, setCopiedTurnIndex] = useState<number | null>(null);
  const [feedbackEditorIndex, setFeedbackEditorIndex] = useState<number | null>(null);
  const [feedbackReason, setFeedbackReason] = useState<FeedbackReason | "">("");
  const [feedbackComment, setFeedbackComment] = useState("");
  const [feedbackSaving, setFeedbackSaving] = useState(false);
  const [deleteConvTarget, setDeleteConvTarget] = useState<ConversationSummary | null>(null);
  const toast = useToast();

  const abortRef = useRef<AbortController | null>(null);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const streamTargetRef = useRef("");
  const displayedLenRef = useRef(0);
  const rafRef = useRef<number | null>(null);
  const drainWaiterRef = useRef<(() => void) | null>(null);

  const loadFilterOptions = useCallback(() => {
    void Promise.all([
      api<DocumentRow[]>("/v1/documents?limit=200").then((items) => {
        const ready = items.filter((item) => item.active_version_id);
        setDocs(ready);
        if (items.length < 200) {
          const validIds = new Set(ready.map((item) => item.id));
          setFilterState((prev) => {
            const kept = prev.documentIds.filter((id) => validIds.has(id));
            return kept.length === prev.documentIds.length ? prev : { ...prev, documentIds: kept };
          });
        }
      }),
      api<Facets>("/v1/documents/facets").then(setFacets),
    ]).catch(() => undefined);
  }, []);

  const loadConversations = useCallback(() => {
    void api<ConversationSummary[]>("/v1/conversations")
      .then(setConversations)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    if (isActive) {
      loadFilterOptions();
      loadConversations();
    }
  }, [isActive, loadFilterOptions, loadConversations]);

  useEffect(() => {
    if (resetSignal && resetSignal > 0) {
      startNewConversation();
    }
  }, [resetSignal]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length, pendingQuestion]);

  useEffect(() => {
    const el = scrollAreaRef.current;
    if (!el || !streamingText) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distanceFromBottom < 160) {
      el.scrollTop = el.scrollHeight;
    }
  }, [streamingText]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 176)}px`;
  }, [query]);

  const activeFilters = countActiveFilters(filterState);

  function resetStreamSmoother() {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    streamTargetRef.current = "";
    displayedLenRef.current = 0;
    drainWaiterRef.current?.();
    drainWaiterRef.current = null;
  }

  function pumpStreamSmoother() {
    if (rafRef.current !== null) return;
    const step = () => {
      const target = streamTargetRef.current;
      const remaining = target.length - displayedLenRef.current;
      if (remaining <= 0) {
        rafRef.current = null;
        const done = drainWaiterRef.current;
        drainWaiterRef.current = null;
        done?.();
        return;
      }
      // Smooth adaptive pacing: gentle 2 chars/frame when steady, speeds up smoothly on bursts
      const advance = Math.max(2, Math.ceil(remaining * 0.18));
      displayedLenRef.current = Math.min(target.length, displayedLenRef.current + advance);
      setStreamingText(target.slice(0, displayedLenRef.current));
      rafRef.current = requestAnimationFrame(step);
    };
    rafRef.current = requestAnimationFrame(step);
  }

  function waitForStreamDrain(signal: AbortSignal): Promise<void> {
    if (signal.aborted || displayedLenRef.current >= streamTargetRef.current.length) {
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      const finish = () => {
        signal.removeEventListener("abort", finish);
        if (drainWaiterRef.current === finish) {
          drainWaiterRef.current = null;
        }
        resolve();
      };
      drainWaiterRef.current = finish;
      signal.addEventListener("abort", finish, { once: true });
      pumpStreamSmoother();
    });
  }

  useEffect(() => {
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, []);

  function startNewConversation() {
    abortRef.current?.abort();
    resetStreamSmoother();
    setTurns([]);
    setActiveConversationId(null);
    setHits(null);
    setPendingQuestion(null);
    setStreamingText("");
    setStreamStatus(null);
    setSelectedSource(null);
    setFeedbackEditorIndex(null);
    setError("");
    setShowMobileHistory(false);
    setTimeout(() => textareaRef.current?.focus(), 0);
  }

  async function openConversation(conversationId: string) {
    setLoadingHistory(true);
    setError("");
    try {
      const history = await api<ChatTurn[]>(`/v1/conversations/${conversationId}`);
      setMode("chat");
      setTurns(history);
      setActiveConversationId(conversationId);
      setSelectedSource(null);
      setFeedbackEditorIndex(null);
      setShowMobileHistory(false);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoadingHistory(false);
    }
  }

  async function removeConversation(conversationId: string) {
    try {
      await api(`/v1/conversations/${conversationId}`, { method: "DELETE" });
      setConversations((prev) => prev.filter((item) => item.id !== conversationId));
      if (activeConversationId === conversationId) {
        startNewConversation();
      }
      setDeleteConvTarget(null);
      toast.success("Đã xóa cuộc hội thoại.");
    } catch (caught) {
      toast.error(errorMessage(caught));
    }
  }

  function stopStreaming() {
    abortRef.current?.abort();
    resetStreamSmoother();
    setBusy(false);
    setPendingQuestion(null);
    setStreamingText("");
    setStreamStatus(null);
  }

  function openSourceSelection(next: SourceSelection) {
    setSelectedSource(next);
    if (typeof window !== "undefined" && window.innerWidth >= 1024 && window.innerWidth < 1536) {
      setShowDesktopHistory(false);
    }
  }

  function selectCitation(citation: Citation) {
    openSourceSelection({
      title: citation.title,
      url: citation.url,
      page: citation.page,
      page_end: citation.page_end,
      headings: citation.headings,
      quote: citation.quote,
    });
  }

  function selectHit(hit: Hit) {
    openSourceSelection({
      title: hit.title,
      url: `/v1/documents/${hit.document_id}/versions/${hit.version_id}/content`,
      page: hit.page,
      page_end: hit.page_end,
      headings: hit.headings,
      quote: hit.text,
      score: hit.score,
    });
  }

  async function runQuery(text: string, overrideFilters?: FilterState) {
    const trimmed = text.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError("");
    setLastQuery(trimmed);
    setLastFailedQuery(null);
    setShowFilters(false);
    const filters = toApiFilters(overrideFilters ?? filterState);

    try {
      if (mode === "chat") {
        const conversation_id = activeConversationId || turns.at(-1)?.response.conversation_id;
        resetStreamSmoother();
        setPendingQuestion(trimmed);
        setStreamingText("");
        setStreamStatus({ stage: "retrieving" });
        setQuery("");
        const controller = new AbortController();
        abortRef.current = controller;
        let receivedDelta = false;

        const answer = await streamChat(
          { question: trimmed, conversation_id, filters },
          {
            onStatus: setStreamStatus,
            onDelta: (delta) => {
              receivedDelta = true;
              if (delta.reset) {
                resetStreamSmoother();
                streamTargetRef.current = delta.text;
                setStreamingText("");
              } else {
                streamTargetRef.current += delta.text;
              }
              pumpStreamSmoother();
            },
            onResult: () => undefined,
          },
          controller.signal,
        );

        if (!receivedDelta && answer.answer && !controller.signal.aborted) {
          streamTargetRef.current = answer.answer;
          pumpStreamSmoother();
        }
        if (!controller.signal.aborted) {
          await waitForStreamDrain(controller.signal);
        }
        if (controller.signal.aborted) {
          return;
        }

        resetStreamSmoother();
        setActiveConversationId(answer.conversation_id);
        setTurns((prev) => [
          ...prev,
          { message_id: answer.message_id || undefined, question: trimmed, response: answer, feedback: null },
        ]);
        setPendingQuestion(null);
        setStreamingText("");
        setStreamStatus(null);
        if (answer.citations[0] && window.innerWidth >= 1280) {
          selectCitation(answer.citations[0]);
        }

        // Sync persisted history to guarantee ACL-consistent state
        const persisted = await api<ChatTurn[]>(`/v1/conversations/${answer.conversation_id}`);
        if (persisted.length > 0) {
          setTurns(persisted);
        }
        loadConversations();
      } else {
        const result = await api<Hit[]>("/v1/search", json("POST", { query: trimmed, filters }));
        setHits(result);
        if (result[0] && window.innerWidth >= 1280) {
          selectHit(result[0]);
        }
      }
    } catch (caught) {
      if (caught instanceof DOMException && caught.name === "AbortError") {
        return;
      }
      setLastFailedQuery(trimmed);
      setError(errorMessage(caught));
    } finally {
      resetStreamSmoother();
      setBusy(false);
      setPendingQuestion(null);
      setStreamingText("");
      setStreamStatus(null);
      abortRef.current = null;
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    void runQuery(query);
  }

  function handleTextareaKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void runQuery(query);
    }
  }

  function getTurnMessageId(turn: ChatTurn): string | null {
    return turn.message_id || turn.response.message_id || null;
  }

  async function saveFeedback(
    index: number,
    rating: FeedbackRating,
    reason?: FeedbackReason | "",
    comment?: string,
    silent = false,
  ) {
    const turn = turns[index];
    const messageId = turn ? getTurnMessageId(turn) : null;
    if (!messageId) {
      toast.error("Không tìm thấy mã tin nhắn để lưu phản hồi.");
      return;
    }
    setFeedbackSaving(true);
    try {
      const payload: { rating: FeedbackRating; reason?: FeedbackReason; comment?: string } = { rating };
      if (rating === "down") {
        if (reason) payload.reason = reason;
        if (comment?.trim()) payload.comment = comment.trim();
      }
      const saved = await api<MessageFeedback>(`/v1/messages/${messageId}/feedback`, json("PUT", payload));
      setTurns((prev) =>
        prev.map((item, idx) => (idx === index ? { ...item, feedback: saved } : item)),
      );
      if (!silent) {
        toast.success(rating === "up" ? "Cảm ơn phản hồi tích cực của bạn!" : "Đã lưu góp ý cải thiện.");
      }
    } catch (caught) {
      toast.error(errorMessage(caught));
    } finally {
      setFeedbackSaving(false);
    }
  }

  async function removeFeedback(index: number) {
    const turn = turns[index];
    const messageId = turn ? getTurnMessageId(turn) : null;
    if (!messageId) return;
    setFeedbackSaving(true);
    try {
      await api(`/v1/messages/${messageId}/feedback`, { method: "DELETE" });
      setTurns((prev) =>
        prev.map((item, idx) => (idx === index ? { ...item, feedback: null } : item)),
      );
      if (feedbackEditorIndex === index) {
        setFeedbackEditorIndex(null);
      }
    } catch (caught) {
      toast.error(errorMessage(caught));
    } finally {
      setFeedbackSaving(false);
    }
  }

  function handleThumbUp(index: number) {
    const current = turns[index]?.feedback;
    if (feedbackEditorIndex === index) {
      setFeedbackEditorIndex(null);
    }
    if (current?.rating === "up") {
      void removeFeedback(index);
      return;
    }
    void saveFeedback(index, "up");
  }

  function handleThumbDown(index: number) {
    const current = turns[index]?.feedback;
    if (current?.rating === "down" && feedbackEditorIndex !== index) {
      void removeFeedback(index);
      return;
    }
    setFeedbackReason(current?.reason || "");
    setFeedbackComment(current?.comment || "");
    setFeedbackEditorIndex(index);
    if (current?.rating !== "down") {
      void saveFeedback(index, "down", current?.reason || "", current?.comment || "", true);
    }
  }

  async function copyTurnAnswer(turn: ChatTurn, index: number) {
    const lines = [turn.response.answer];
    if (turn.response.citations.length > 0) {
      lines.push("", "Nguồn trích dẫn:");
      turn.response.citations.forEach((citation, cIndex) => {
        const meta = sourceMeta(citation.page, citation.page_end, citation.headings);
        lines.push(`[${cIndex + 1}] ${citation.title}${meta ? ` (${meta})` : ""} — "${citation.quote}"`);
      });
    }
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      setCopiedTurnIndex(index);
      toast.success("Đã sao chép câu trả lời và trích dẫn.");
      setTimeout(() => {
        setCopiedTurnIndex((current) => (current === index ? null : current));
      }, 2000);
    } catch {
      toast.error("Không thể sao chép vào clipboard trên trình duyệt này.");
    }
  }

  const filteredConversations = (() => {
    const q = historySearch.trim().toLowerCase();
    return q
      ? conversations.filter((item) => item.title.toLowerCase().includes(q))
      : conversations;
  })();

  function renderHistoryBody(inSheet = false) {
    return (
      <div className={cn("flex flex-col", !inSheet && "h-full min-h-0")}>
        <div className={cn("space-y-2", inSheet ? "pb-3" : "p-3")}>
          <Button
            variant="outline"
            size="sm"
            className="w-full justify-start gap-2 bg-card"
            onClick={startNewConversation}
          >
            <SquarePen className="h-3.5 w-3.5" /> Phiên mới
          </Button>
          {conversations.length > 0 && (
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={historySearch}
                onChange={(e) => setHistorySearch(e.target.value)}
                placeholder="Tìm hội thoại…"
                className="h-8 pl-8 text-xs"
              />
            </div>
          )}
        </div>

        <div className={cn(!inSheet && "flex-1 overflow-y-auto px-2 pb-3")}>
          {loadingHistory ? (
            <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
              <Spinner /> Đang tải hội thoại…
            </div>
          ) : conversations.length === 0 ? (
            <div className="px-3 py-8 text-center">
              <History className="mx-auto h-5 w-5 text-muted-foreground" />
              <p className="mt-2 text-xs font-medium text-foreground">Chưa có lịch sử</p>
              <p className="mt-1 text-xs text-muted-foreground">
                Các cuộc trò chuyện của bạn sẽ xuất hiện tại đây.
              </p>
            </div>
          ) : filteredConversations.length === 0 ? (
            <div className="px-3 py-8 text-center text-xs text-muted-foreground">
              Không tìm thấy hội thoại phù hợp.
            </div>
          ) : (
            <div className="space-y-0.5">
              <p className="px-2.5 pb-1 pt-1 text-xs font-medium text-muted-foreground">
                Gần đây ({filteredConversations.length})
              </p>
              {filteredConversations.map((item) => {
                const active = item.id === activeConversationId;
                return (
                  <div
                    key={item.id}
                    className={cn(
                      "group flex items-center gap-1 rounded-lg px-2.5 py-2 transition-colors",
                      active
                        ? "bg-primary-soft text-primary"
                        : "text-foreground/90 hover:bg-muted/70",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => void openConversation(item.id)}
                      className="min-w-0 flex-1 cursor-pointer text-left"
                    >
                      <p className="truncate text-xs font-medium leading-5">{item.title}</p>
                      <p className="truncate text-xs text-muted-foreground">
                        {item.message_count} lượt · {formatRelativeTime(item.updated_at)}
                      </p>
                    </button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className={cn(
                        "h-6 w-6 shrink-0 text-muted-foreground transition-opacity hover:bg-danger/10 hover:text-danger",
                        active ? "opacity-100" : "opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus-visible:opacity-100",
                      )}
                      aria-label={`Xóa hội thoại ${item.title}`}
                      onClick={() => setDeleteConvTarget(item)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 w-full overflow-hidden bg-background">
      {/* Desktop collapsible conversation history sidebar */}
      {showDesktopHistory && (
        <aside className="hidden h-full w-64 shrink-0 flex-col border-r border-border bg-card/40 lg:flex">
          <div className="flex h-12 shrink-0 items-center justify-between border-b border-border/60 px-3">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <History className="h-3.5 w-3.5 text-muted-foreground" />
              Lịch sử hội thoại
            </span>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground"
              aria-label="Thu gọn lịch sử hội thoại"
              title="Thu gọn lịch sử"
              onClick={() => setShowDesktopHistory(false)}
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>
          {renderHistoryBody()}
        </aside>
      )}

      {/* Main chatbot column */}
      <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col">
        {/* Slim ChatGPT / Gemini style top toolbar */}
        <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border/60 bg-background/80 px-3 backdrop-blur-sm sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            {/* Desktop history open button (only shown while history panel is hidden) */}
            {!showDesktopHistory && (
              <Button
                variant="ghost"
                size="sm"
                className="hidden h-8 gap-1.5 px-2.5 text-xs lg:inline-flex"
                title="Mở lịch sử hội thoại"
                onClick={() => {
                  setShowDesktopHistory(true);
                  loadConversations();
                }}
              >
                <PanelLeft className="h-3.5 w-3.5" />
                <span>Lịch sử</span>
                {conversations.length > 0 && (
                  <span className="rounded-full bg-muted px-1.5 text-xs font-semibold text-muted-foreground">
                    {conversations.length}
                  </span>
                )}
              </Button>
            )}

            {/* Mobile history toggle */}
            <Button
              variant="ghost"
              size="sm"
              className="inline-flex h-8 gap-1.5 px-2.5 text-xs lg:hidden"
              onClick={() => {
                setShowMobileHistory(true);
                loadConversations();
              }}
            >
              <History className="h-3.5 w-3.5" />
              <span>Lịch sử</span>
              {conversations.length > 0 && (
                <span className="rounded-full bg-muted px-1.5 text-xs font-semibold text-muted-foreground">
                  {conversations.length}
                </span>
              )}
            </Button>

            <div
              className={cn("h-4 w-px bg-border/80", showDesktopHistory && "lg:hidden")}
              aria-hidden="true"
            />

            {/* Mode selector pill */}
            <div
              className="inline-flex rounded-lg bg-muted p-0.5"
              role="group"
              aria-label="Chế độ tra cứu"
            >
              <button
                type="button"
                aria-pressed={mode === "chat"}
                onClick={() => setMode("chat")}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                  mode === "chat"
                    ? "bg-card text-foreground shadow-2xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <MessageSquare className="h-3.5 w-3.5" /> Hỏi đáp
              </button>
              <button
                type="button"
                aria-pressed={mode === "search"}
                onClick={() => setMode("search")}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                  mode === "search"
                    ? "bg-card text-foreground shadow-2xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Search className="h-3.5 w-3.5" /> Tìm kiếm
              </button>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            {(turns.length > 0 || hits !== null || activeConversationId) && (
              <Button
                variant="ghost"
                size="sm"
                className="h-8 gap-1.5 px-2.5 text-xs"
                onClick={startNewConversation}
              >
                <SquarePen className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Phiên mới</span>
              </Button>
            )}
          </div>
        </div>

        {/* Scrollable chat / search canvas */}
        <div ref={scrollAreaRef} className="flex-1 overflow-y-auto">
          {mode === "chat" ? (
            turns.length === 0 && !pendingQuestion ? (
              <div className="mx-auto flex min-h-full max-w-3xl flex-col items-center justify-center px-4 py-10 text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary-soft text-primary ring-1 ring-primary/15">
                  <Boxes className="h-6 w-6" strokeWidth={1.8} />
                </div>
                <h2 className="mt-5 text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">
                  Tôi có thể giúp bạn tra cứu gì hôm nay?
                </h2>
                <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-muted-foreground">
                  Đặt câu hỏi về kho tài liệu nội bộ bạn được phép đọc. Mọi câu trả lời đều kèm trích dẫn đối chiếu từng trang.
                </p>

                <div className="mt-7 grid w-full max-w-2xl gap-2.5 text-left sm:grid-cols-2">
                  {(docs.length > 0
                    ? [
                        {
                          title: `Tóm tắt: ${docs[0].title}`,
                          description: "Điểm chính và các quy định quan trọng trong tài liệu gần nhất",
                          query: `Tóm tắt những điểm chính quan trọng trong tài liệu "${docs[0].title}".`,
                          icon: FileText,
                        },
                        ...DEFAULT_STARTER_PROMPTS.slice(1),
                      ]
                    : DEFAULT_STARTER_PROMPTS
                  ).map((sample) => {
                    const Icon = sample.icon;
                    return (
                      <button
                        key={sample.title}
                        type="button"
                        disabled={busy}
                        onClick={() => void runQuery(sample.query)}
                        className="group flex cursor-pointer items-start gap-3 rounded-xl border border-border bg-card p-3.5 text-left shadow-2xs transition-all hover:border-primary/45 hover:bg-primary-soft/45 disabled:opacity-50"
                      >
                        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary-soft text-primary transition-colors group-hover:bg-primary group-hover:text-primary-foreground">
                          <Icon className="h-4 w-4" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <strong className="block truncate text-sm font-medium text-foreground">
                            {sample.title}
                          </strong>
                          <span className="mt-0.5 line-clamp-2 block text-xs text-muted-foreground">
                            {sample.description}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : (
              <div className="mx-auto w-full max-w-3xl space-y-8 px-4 py-6 sm:px-6">
                {turns.map((turn, index) => (
                  <div key={index} className="space-y-5">
                    {/* User message bubble */}
                    <div className="flex justify-end">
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
                            {turn.response.status === "chitchat" && (
                              <Badge variant="secondary">Tự động</Badge>
                            )}
                          </div>
                        )}

                        <MarkdownContent content={turn.response.answer} />

                        {turn.response.status === "insufficient_evidence" && activeFilters > 0 && !busy && (
                          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-muted/45 px-3.5 py-2.5 text-xs text-muted-foreground">
                            <span>
                              Đang bật {activeFilters} bộ lọc metadata — có thể tài liệu liên quan nằm ngoài phạm vi lọc.
                            </span>
                            <Button
                              variant="secondary"
                              size="sm"
                              className="h-7 text-xs"
                              onClick={() => {
                                setFilterState(EMPTY_FILTERS);
                                void runQuery(turn.question, EMPTY_FILTERS);
                              }}
                            >
                              <RotateCcw className="h-3 w-3" /> Bỏ bộ lọc & hỏi lại
                            </Button>
                          </div>
                        )}

                        {/* Citations */}
                        {turn.response.citations.length > 0 && (
                          <div className="space-y-2 pt-1">
                            <span className="text-xs font-medium text-muted-foreground">
                              Nguồn trích dẫn ({turn.response.citations.length}) · bấm để đối chiếu
                            </span>
                            <div className="grid gap-2 sm:grid-cols-2">
                              {turn.response.citations.map((citation, cIndex) => {
                                const active =
                                  selectedSource?.url === citation.url &&
                                  selectedSource?.quote === citation.quote;
                                const meta = sourceMeta(
                                  citation.page,
                                  citation.page_end,
                                  citation.headings,
                                );
                                return (
                                  <button
                                    type="button"
                                    key={`${citation.chunk_id}-${cIndex}`}
                                    onClick={() => selectCitation(citation)}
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
                          </div>
                        )}

                        {/* Subtle action bar */}
                        <div className="space-y-2 pt-0.5">
                          <div className="flex flex-wrap items-center gap-1">
                            <Button
                              variant="ghost"
                              size="sm"
                              title="Sao chép câu trả lời và trích dẫn"
                              aria-label="Sao chép câu trả lời và trích dẫn"
                              className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                              onClick={() => void copyTurnAnswer(turn, index)}
                            >
                              {copiedTurnIndex === index ? (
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

                            {getTurnMessageId(turn) && (
                              <>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  disabled={feedbackSaving}
                                  aria-label="Câu trả lời hữu ích"
                                  aria-pressed={turn.feedback?.rating === "up"}
                                  title="Hữu ích"
                                  className={cn(
                                    "h-7 w-7",
                                    turn.feedback?.rating === "up"
                                      ? "bg-success/12 text-success hover:bg-success/20"
                                      : "text-muted-foreground hover:text-foreground",
                                  )}
                                  onClick={() => handleThumbUp(index)}
                                >
                                  <ThumbsUp className="h-3.5 w-3.5" />
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  disabled={feedbackSaving}
                                  aria-label="Câu trả lời chưa tốt"
                                  aria-pressed={turn.feedback?.rating === "down"}
                                  title="Chưa tốt"
                                  className={cn(
                                    "h-7 w-7",
                                    turn.feedback?.rating === "down"
                                      ? "bg-warning/15 text-warning hover:bg-warning/25"
                                      : "text-muted-foreground hover:text-foreground",
                                  )}
                                  onClick={() => handleThumbDown(index)}
                                >
                                  <ThumbsDown className="h-3.5 w-3.5" />
                                </Button>
                              </>
                            )}

                            {turn.response.citations.length > 0 && !selectedSource && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                                onClick={() => selectCitation(turn.response.citations[0])}
                              >
                                <FileText className="h-3.5 w-3.5" />
                                Xem nguồn ({turn.response.citations.length})
                              </Button>
                            )}

                            {turn.feedback?.rating === "down" &&
                              feedbackEditorIndex !== index &&
                              (turn.feedback.reason || turn.feedback.comment) && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setFeedbackReason(turn.feedback?.reason || "");
                                    setFeedbackComment(turn.feedback?.comment || "");
                                    setFeedbackEditorIndex(index);
                                  }}
                                  className="ml-1 cursor-pointer rounded-full border border-border bg-muted/60 px-2.5 py-0.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
                                >
                                  Đã góp ý
                                  {turn.feedback.reason
                                    ? ` · ${FEEDBACK_REASON_LABELS[turn.feedback.reason] || turn.feedback.reason}`
                                    : ""}
                                </button>
                              )}
                          </div>

                          {feedbackEditorIndex === index && (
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
                                  onClick={() => setFeedbackEditorIndex(null)}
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
                                      onClick={() => setFeedbackReason(selected ? "" : item.value)}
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
                                  onChange={(e) => setFeedbackComment(e.target.value)}
                                  placeholder="Góp ý chi tiết hơn (không bắt buộc)…"
                                  className="h-8 flex-1 text-xs"
                                />
                                <Button
                                  type="button"
                                  size="sm"
                                  className="h-8 text-xs"
                                  disabled={feedbackSaving}
                                  onClick={() => {
                                    void saveFeedback(index, "down", feedbackReason, feedbackComment).then(() => {
                                      setFeedbackEditorIndex(null);
                                    });
                                  }}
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
                ))}

                {/* Streaming / pending turn */}
                {pendingQuestion && (
                  <div className="space-y-5">
                    <div className="flex justify-end">
                      <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-muted px-4 py-2.5 text-sm leading-relaxed text-foreground whitespace-pre-wrap sm:max-w-[78%]">
                        {pendingQuestion}
                      </div>
                    </div>
                    <div className="flex items-start gap-3.5" aria-live="polite">
                      <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary-soft text-primary ring-1 ring-primary/15">
                        <Boxes className="h-3.5 w-3.5 animate-pulse" strokeWidth={1.9} />
                      </div>
                      {streamingText ? (
                        <div className="min-w-0 flex-1 space-y-2">
                          <MarkdownContent content={streamingText} />
                          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            {streamStatus?.stage === "verifying" ? (
                              <>
                                <Spinner className="h-3 w-3 text-primary" />
                                <span>Đang đối chiếu nguồn trích dẫn…</span>
                              </>
                            ) : (
                              <>
                                <span
                                  className="inline-block h-3.5 w-1.5 animate-pulse rounded-xs bg-primary/70"
                                  aria-hidden="true"
                                />
                                <span>Đang tạo câu trả lời…</span>
                              </>
                            )}
                          </div>
                        </div>
                      ) : (
                        <div className="flex items-center gap-2.5 pt-1 text-sm text-muted-foreground">
                          <Spinner className="h-4 w-4 text-primary" />
                          <span>
                            {streamStatus?.stage === "generating"
                              ? "Đang tổng hợp câu trả lời từ các đoạn tài liệu liên quan…"
                              : "Đang lọc dữ liệu & truy xuất thông tin…"}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                )}

                <div ref={bottomRef} className="h-2" />
              </div>
            )
          ) : (
            /* Search mode */
            <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col px-4 py-6 sm:px-6">
              {hits === null ? (
                <div className="flex flex-1 flex-col items-center justify-center py-10 text-center">
                  <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-border bg-card text-foreground shadow-xs">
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
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => {
                            setFilterState(EMPTY_FILTERS);
                            void runQuery(lastQuery, EMPTY_FILTERS);
                          }}
                        >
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
                        onClick={() => selectHit(hit)}
                        className={cn(
                          "block w-full cursor-pointer rounded-xl border bg-card p-4 text-left transition-colors hover:border-primary/40",
                          active ? "border-primary bg-accent/35 shadow-2xs" : "border-border",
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
          )}
        </div>

        {/* Bottom-anchored ChatGPT / Gemini style composer */}
        <div className="shrink-0 bg-gradient-to-t from-background via-background to-background/85 px-3 pb-3 pt-2 sm:px-6">
          <div className="mx-auto w-full max-w-3xl space-y-2">
            {error && (
              <div className="flex flex-wrap items-center gap-2">
                <ErrorAlert error={error} className="flex-1" />
                {lastFailedQuery && !busy && (
                  <Button variant="outline" size="sm" onClick={() => void runQuery(lastFailedQuery)}>
                    <RotateCcw className="h-3.5 w-3.5" /> Thử lại
                  </Button>
                )}
              </div>
            )}

            {!showFilters && activeFilters > 0 && (
              <ActiveFilterPills
                docs={docs}
                value={filterState}
                onChange={setFilterState}
                className="mt-0"
              />
            )}

            {showFilters && (
              <div className="overflow-hidden rounded-2xl border border-border bg-card shadow-lg">
                <div className="flex items-center justify-between border-b border-border/70 px-4 py-2.5">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-foreground">
                    <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground" />
                    Bộ lọc phạm vi tìm kiếm
                  </span>
                  <div className="flex items-center gap-1.5">
                    {activeFilters > 0 && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-xs"
                        onClick={() => setFilterState(EMPTY_FILTERS)}
                      >
                        Xóa lọc
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7"
                      aria-label="Đóng bộ lọc"
                      onClick={() => setShowFilters(false)}
                    >
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="max-h-[42vh] overflow-y-auto p-3">
                  <FilterBar
                    docs={docs}
                    facets={facets}
                    value={filterState}
                    onChange={setFilterState}
                    className="border-0 bg-transparent p-1"
                  />
                </div>
              </div>
            )}

            <form
              onSubmit={handleSubmit}
              className="rounded-2xl border border-border bg-card shadow-sm transition-shadow focus-within:border-ring/60 focus-within:ring-2 focus-within:ring-ring/15"
            >
              <label className="sr-only" htmlFor="rag-query-input">
                Câu hỏi hoặc từ khóa
              </label>
              <textarea
                ref={textareaRef}
                id="rag-query-input"
                rows={1}
                value={query}
                maxLength={2000}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={handleTextareaKeyDown}
                placeholder={
                  mode === "chat"
                    ? "Hỏi bất cứ điều gì về tài liệu nội bộ…"
                    : "Nhập từ khóa để tìm văn bản gốc…"
                }
                className="min-h-[46px] max-h-44 w-full resize-none bg-transparent px-4 pb-1.5 pt-3 text-sm leading-6 text-foreground placeholder:text-muted-foreground/75 focus:outline-none"
              />
              <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5 pt-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    type="button"
                    variant={showFilters || activeFilters > 0 ? "secondary" : "ghost"}
                    size="sm"
                    aria-expanded={showFilters}
                    className="h-8 gap-1.5 rounded-full px-3 text-xs"
                    onClick={() => {
                      const next = !showFilters;
                      setShowFilters(next);
                      if (next) loadFilterOptions();
                    }}
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" />
                    <span>Bộ lọc</span>
                    {activeFilters > 0 && (
                      <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-xs font-semibold text-primary-foreground">
                        {activeFilters}
                      </span>
                    )}
                  </Button>
                  {activeFilters > 0 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-8 rounded-full px-2.5 text-xs text-muted-foreground hover:text-foreground"
                      onClick={() => setFilterState(EMPTY_FILTERS)}
                    >
                      <X className="h-3.5 w-3.5" /> Xóa lọc
                    </Button>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  {busy && mode === "chat" ? (
                    <Button
                      type="button"
                      variant="destructive"
                      size="icon"
                      className="h-8 w-8 rounded-full"
                      aria-label="Dừng tạo câu trả lời"
                      title="Dừng"
                      onClick={stopStreaming}
                    >
                      <Square className="h-3.5 w-3.5 fill-current" />
                    </Button>
                  ) : (
                    <Button
                      type="submit"
                      size="icon"
                      className="h-8 w-8 rounded-full"
                      disabled={busy || !query.trim()}
                      aria-label={mode === "chat" ? "Gửi câu hỏi" : "Tìm kiếm"}
                      title={mode === "chat" ? "Gửi (Enter)" : "Tìm kiếm (Enter)"}
                    >
                      {busy ? <Spinner className="h-3.5 w-3.5" /> : <ArrowUp className="h-4 w-4" />}
                    </Button>
                  )}
                </div>
              </div>
            </form>

            <p className="text-center text-xs text-muted-foreground">
              Ragent chỉ trả lời dựa trên tài liệu bạn được phép đọc.
            </p>
          </div>
        </div>
      </div>

      {/* Desktop full-height right split-pane preview */}
      {selectedSource && (
        <div className="hidden h-full w-[390px] shrink-0 border-l border-border xl:block">
          <SourcePreviewPane
            selection={selectedSource}
            onClose={() => setSelectedSource(null)}
            embedded
          />
        </div>
      )}

      {/* Mobile / tablet sheet preview */}
      <div className="xl:hidden">
        <Sheet
          open={Boolean(selectedSource)}
          onClose={() => setSelectedSource(null)}
          title={selectedSource?.title || "Nguồn trích dẫn"}
          className="max-w-xl"
        >
          {selectedSource && (
            <SourcePreviewPane
              selection={selectedSource}
              onClose={() => setSelectedSource(null)}
              embedded
              hideHeader
            />
          )}
        </Sheet>
      </div>

      {/* Mobile conversation history sheet */}
      <div className="lg:hidden">
        <Sheet
          open={showMobileHistory}
          onClose={() => setShowMobileHistory(false)}
          title="Lịch sử hội thoại"
          description="Các cuộc trò chuyện gần đây của bạn (tự động ẩn nội dung đã bị thu hồi quyền)."
        >
          {renderHistoryBody(true)}
        </Sheet>
      </div>

      <ConfirmDialog
        open={Boolean(deleteConvTarget)}
        title="Xóa cuộc hội thoại?"
        description={
          deleteConvTarget
            ? `Toàn bộ lịch sử của cuộc hội thoại "${deleteConvTarget.title}" sẽ bị xóa vĩnh viễn.`
            : ""
        }
        confirmLabel="Xóa hội thoại"
        destructive
        onCancel={() => setDeleteConvTarget(null)}
        onConfirm={() => {
          if (deleteConvTarget) void removeConversation(deleteConvTarget.id);
        }}
      />
    </div>
  );
}

import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router";
import {
  ArrowDown,
  ArrowUp,
  Boxes,
  CalendarClock,
  Check,
  Download,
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
  X,
} from "lucide-react";
import { api, json, streamChat } from "@/lib/api";
import { clearDraft, readDraft, writeDraft } from "@/lib/preferences";
import { queryKeys } from "@/lib/query";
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
import { cn, errorMessage, sourceMeta } from "@/lib/utils";
import { MarkdownContent } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { Sheet } from "@/components/ui/sheet";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { SimpleTooltip } from "@/components/ui/tooltip";
import { ChatTurnItem } from "./ChatTurnItem";
import { ActiveFilterPills, countActiveFilters, EMPTY_FILTERS, FilterBar, type FilterState } from "./FilterBar";
import { HistoryPanel } from "./HistoryPanel";
import { SearchResultsView } from "./SearchResultsView";
import { SourcePreviewPane } from "./SourcePreviewPane";
import { useStreamSmoother } from "./useStreamSmoother";

type PromptCategory = "all" | "hr" | "finance" | "it" | "legal";

type StarterPrompt = {
  title: string;
  description: string;
  query: string;
  category: Exclude<PromptCategory, "all">;
  icon: typeof FileCheck2;
};

const PROMPT_CATEGORIES: { id: PromptCategory; label: string }[] = [
  { id: "all", label: "Tất cả" },
  { id: "hr", label: "Nhân sự" },
  { id: "finance", label: "Tài chính" },
  { id: "it", label: "IT & Bảo mật" },
  { id: "legal", label: "Pháp chế & Quy trình" },
];

const DEFAULT_STARTER_PROMPTS: StarterPrompt[] = [
  {
    title: "Tóm tắt chính sách nội bộ",
    description: "Nắm nhanh quy định, hạn mức và điều kiện áp dụng",
    query: "Tóm tắt các chính sách nội bộ quan trọng đang có hiệu lực trong kho tài liệu.",
    category: "legal",
    icon: FileCheck2,
  },
  {
    title: "Quy trình thanh toán & hoàn ứng",
    description: "Kiểm tra chứng từ cần thiết và cấp phê duyệt",
    query: "Quy trình đề nghị hoàn ứng chi phí công tác cần những chứng từ và cấp duyệt nào?",
    category: "finance",
    icon: Receipt,
  },
  {
    title: "Chế độ nghỉ phép & làm việc",
    description: "Tra cứu ngày phép năm và quy định xin nghỉ",
    query: "Chính sách nghỉ phép năm và quy trình đăng ký nghỉ phép hiện hành là gì?",
    category: "hr",
    icon: CalendarClock,
  },
  {
    title: "Quy định bảo mật & phân quyền",
    description: "Nguyên tắc truy cập hệ thống và dữ liệu nội bộ",
    query: "Các nguyên tắc bảo mật thông tin và cấp quyền truy cập hệ thống nội bộ gồm những gì?",
    category: "it",
    icon: ShieldCheck,
  },
  {
    title: "Quy trình tiếp nhận nhân sự mới",
    description: "Danh sách thủ tục, cấp thiết bị và tài khoản onboarding",
    query: "Quy trình onboarding nhân sự mới gồm những bước và bộ phận phối hợp nào?",
    category: "hr",
    icon: FileText,
  },
  {
    title: "Hạn mức duyệt mua sắm & hợp đồng",
    description: "Ngưỡng chi phí cần duyệt 1 cấp và 2 cấp quản lý",
    query: "Hạn mức chi phí nào cần quản lý phê duyệt và ngưỡng nào cần trình lên ban giám đốc?",
    category: "finance",
    icon: Receipt,
  },
  {
    title: "Xử lý sự cố kỹ thuật & VPN",
    description: "Hướng dẫn khắc phục lỗi truy cập và gửi yêu cầu IT",
    query: "Hướng dẫn xử lý sự cố VPN hoặc đăng nhập SSO và cách tạo phiếu hỗ trợ IT?",
    category: "it",
    icon: ShieldCheck,
  },
  {
    title: "Rà soát điều khoản hợp đồng",
    description: "Kiểm tra điều khoản thanh toán, bảo mật NDA và gia hạn",
    query: "Các lưu ý pháp lý và điều khoản bắt buộc khi ký kết hợp đồng với nhà cung cấp mới là gì?",
    category: "legal",
    icon: FileCheck2,
  },
];

const EMPTY_FACETS: Facets = {
  categories: [],
  tags: [],
  departments: [],
  source_ids: [],
  media_types: [],
};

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

function getTurnMessageId(turn: ChatTurn): string | null {
  return turn.message_id || turn.response.message_id || null;
}

const STREAM_STEPS = [
  { id: "retrieving", label: "Truy xuất" },
  { id: "generating", label: "Tổng hợp" },
  { id: "verifying", label: "Đối chiếu nguồn" },
] as const;

function StreamStepper({
  stage,
  hasText,
}: {
  stage: StreamStatus["stage"] | undefined;
  hasText: boolean;
}) {
  const activeIdx =
    stage === "verifying" ? 2 : stage === "generating" || hasText ? 1 : 0;

  return (
    <div
      className="inline-flex flex-wrap items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1 text-xs shadow-2xs"
      aria-label="Tiến trình trả lời"
    >
      {STREAM_STEPS.map((step, idx) => {
        const done = idx < activeIdx;
        const active = idx === activeIdx;
        return (
          <span key={step.id} className="inline-flex items-center gap-1.5">
            {idx > 0 && <span className="text-muted-foreground/50">→</span>}
            <span
              className={cn(
                "inline-flex items-center gap-1 font-medium transition-colors",
                done && "text-success",
                active && "text-primary",
                !done && !active && "text-muted-foreground",
              )}
            >
              {done ? (
                <Check className="h-3 w-3" />
              ) : active ? (
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary" />
              ) : (
                <span className="h-1.5 w-1.5 rounded-full bg-muted-foreground/40" />
              )}
              {step.label}
            </span>
          </span>
        );
      })}
    </div>
  );
}

export function AskWorkspace({ resetSignal }: { resetSignal?: number }) {
  const { conversationId: routeConversationId } = useParams<{ conversationId?: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const toast = useToast();

  const [mode, setMode] = useState<"chat" | "search">("chat");
  const [query, setQuery] = useState(() => readDraft("ask-composer"));
  const [promptCategory, setPromptCategory] = useState<PromptCategory>("all");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [streamStatus, setStreamStatus] = useState<StreamStatus | null>(null);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [lastQuery, setLastQuery] = useState("");
  const [lastFailedQuery, setLastFailedQuery] = useState<string | null>(null);

  const [showFilters, setShowFilters] = useState(false);
  const [showDesktopHistory, setShowDesktopHistory] = useState(
    () => typeof window !== "undefined" && window.innerWidth >= 1536,
  );
  const [showMobileHistory, setShowMobileHistory] = useState(false);
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const [historySearch, setHistorySearch] = useState("");
  const [debouncedHistorySearch, setDebouncedHistorySearch] = useState("");
  const [activeConversationId, setActiveConversationId] = useState<string | null>(
    routeConversationId || null,
  );
  const [loadingConversation, setLoadingConversation] = useState(false);
  const [filterState, setFilterState] = useState<FilterState>(EMPTY_FILTERS);
  const [selectedSource, setSelectedSource] = useState<SourceSelection | null>(null);
  const [copiedTurnIndex, setCopiedTurnIndex] = useState<number | null>(null);
  const [feedbackEditorIndex, setFeedbackEditorIndex] = useState<number | null>(null);
  const [feedbackReason, setFeedbackReason] = useState<FeedbackReason | "">("");
  const [feedbackComment, setFeedbackComment] = useState("");
  const [feedbackSaving, setFeedbackSaving] = useState(false);
  const [deleteConvTarget, setDeleteConvTarget] = useState<ConversationSummary | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const skipNextRouteLoadRef = useRef<string | null>(null);

  const smoother = useStreamSmoother();

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedHistorySearch(historySearch.trim()), 220);
    return () => clearTimeout(timer);
  }, [historySearch]);

  useEffect(() => {
    writeDraft("ask-composer", query);
  }, [query]);

  const { data: conversations = [], isLoading: loadingConversations } = useQuery({
    queryKey: debouncedHistorySearch
      ? queryKeys.conversationsSearch(debouncedHistorySearch)
      : queryKeys.conversations,
    queryFn: () =>
      api<ConversationSummary[]>(
        debouncedHistorySearch
          ? `/v1/conversations?q=${encodeURIComponent(debouncedHistorySearch)}`
          : "/v1/conversations",
      ),
  });

  const { data: docs = [] } = useQuery({
    queryKey: ["documents", "filter-options"],
    queryFn: async () => {
      const items = await api<DocumentRow[]>("/v1/documents?limit=200");
      return items.filter((item) => item.active_version_id);
    },
  });

  const { data: facets = EMPTY_FACETS } = useQuery({
    queryKey: queryKeys.documentsFacets,
    queryFn: () => api<Facets>("/v1/documents/facets"),
  });

  // Drop stale document IDs from filter state when docs refresh
  useEffect(() => {
    if (docs.length === 0 || docs.length >= 200) return;
    const validIds = new Set(docs.map((item) => item.id));
    setFilterState((prev) => {
      const kept = prev.documentIds.filter((id) => validIds.has(id));
      return kept.length === prev.documentIds.length ? prev : { ...prev, documentIds: kept };
    });
  }, [docs]);

  // Load conversation when URL param changes (supports F5 refresh & Back/Forward)
  useEffect(() => {
    if (!routeConversationId) {
      if (activeConversationId && !busy) {
        setActiveConversationId(null);
        setTurns([]);
        setSelectedSource(null);
        setFeedbackEditorIndex(null);
      }
      return;
    }
    if (skipNextRouteLoadRef.current === routeConversationId) {
      skipNextRouteLoadRef.current = null;
      return;
    }
    let cancelled = false;
    setLoadingConversation(true);
    setError("");
    void api<ChatTurn[]>(`/v1/conversations/${routeConversationId}`)
      .then((history) => {
        if (cancelled) return;
        setMode("chat");
        setTurns(history);
        setActiveConversationId(routeConversationId);
        setSelectedSource(null);
        setFeedbackEditorIndex(null);
      })
      .catch((caught) => {
        if (cancelled) return;
        setError(errorMessage(caught));
      })
      .finally(() => {
        if (!cancelled) setLoadingConversation(false);
      });
    return () => {
      cancelled = true;
    };
  }, [routeConversationId]);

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
    if (!el || !smoother.streamingText) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distanceFromBottom < 160) {
      el.scrollTop = el.scrollHeight;
    }
  }, [smoother.streamingText]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 176)}px`;
  }, [query]);

  const activeFilters = countActiveFilters(filterState);

  const starterPrompts = useMemo(() => {
    const base: StarterPrompt[] =
      docs.length > 0 && promptCategory === "all"
        ? [
            {
              title: `Tóm tắt: ${docs[0].title}`,
              description: "Điểm chính và các quy định quan trọng trong tài liệu gần nhất",
              query: `Tóm tắt những điểm chính quan trọng trong tài liệu "${docs[0].title}".`,
              category: "legal",
              icon: FileText,
            },
            ...DEFAULT_STARTER_PROMPTS.slice(1),
          ]
        : DEFAULT_STARTER_PROMPTS;
    if (promptCategory === "all") return base.slice(0, 4);
    return base.filter((p) => p.category === promptCategory);
  }, [docs, promptCategory]);

  function startNewConversation() {
    abortRef.current?.abort();
    smoother.reset();
    setTurns([]);
    setActiveConversationId(null);
    setHits(null);
    setPendingQuestion(null);
    setStreamStatus(null);
    setSelectedSource(null);
    setFeedbackEditorIndex(null);
    setError("");
    setShowMobileHistory(false);
    if (routeConversationId) {
      void navigate("/ask");
    }
    setTimeout(() => textareaRef.current?.focus(), 0);
  }

  function openConversation(conversationId: string) {
    setShowMobileHistory(false);
    if (routeConversationId === conversationId) return;
    void navigate(`/ask/${conversationId}`);
  }

  async function removeConversation(conversationId: string) {
    try {
      await api(`/v1/conversations/${conversationId}`, { method: "DELETE" });
      await queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
      await queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
      if (activeConversationId === conversationId) {
        startNewConversation();
      }
      setDeleteConvTarget(null);
      toast.success("Đã xóa cuộc hội thoại.");
    } catch (caught) {
      toast.error(errorMessage(caught));
    }
  }

  async function togglePinConversation(item: ConversationSummary) {
    try {
      await api(
        `/v1/conversations/${item.id}`,
        json("PATCH", { pinned: !item.pinned }),
      );
      await queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
      await queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
      toast.success(item.pinned ? "Đã bỏ ghim hội thoại." : "Đã ghim hội thoại lên đầu.");
    } catch (caught) {
      toast.error(errorMessage(caught));
    }
  }

  async function renameConversation(item: ConversationSummary, nextTitle: string) {
    try {
      await api(
        `/v1/conversations/${item.id}`,
        json("PATCH", { title: nextTitle }),
      );
      await queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
      await queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
      toast.success("Đã đổi tên hội thoại.");
    } catch (caught) {
      toast.error(errorMessage(caught));
    }
  }

  function exportConversationMarkdown() {
    if (turns.length === 0) return;
    const activeConv = conversations.find((c) => c.id === activeConversationId);
    const title = activeConv?.title || turns[0]?.question.slice(0, 80) || "Hoi-thoai-Ragent";
    const lines: string[] = [
      `# ${title}`,
      "",
      `> Xuất từ Ragent vào lúc ${new Date().toLocaleString("vi-VN")}`,
      "",
    ];
    turns.forEach((turn, idx) => {
      lines.push(`## Câu hỏi ${idx + 1}`, "", turn.question, "", "### Trả lời", "", turn.response.answer, "");
      if (turn.response.citations.length > 0) {
        lines.push("**Nguồn trích dẫn:**", "");
        turn.response.citations.forEach((c, cIdx) => {
          const meta = sourceMeta(c.page, c.page_end, c.headings);
          lines.push(`- [${cIdx + 1}] **${c.title}**${meta ? ` (${meta})` : ""}: "${c.quote}"`);
        });
        lines.push("");
      }
      lines.push("---", "");
    });
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    const slug = title
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48);
    link.href = url;
    link.download = `${slug || "ragent-conversation"}.md`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    toast.success("Đã tải xuống tệp Markdown kèm trích dẫn.");
  }

  function stopStreaming() {
    abortRef.current?.abort();
    smoother.reset();
    setBusy(false);
    setPendingQuestion(null);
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
    clearDraft("ask-composer");
    setBusy(true);
    setError("");
    setLastQuery(trimmed);
    setLastFailedQuery(null);
    setShowFilters(false);
    const filters = toApiFilters(overrideFilters ?? filterState);

    try {
      if (mode === "chat") {
        const conversation_id = activeConversationId || turns.at(-1)?.response.conversation_id;
        smoother.reset();
        setPendingQuestion(trimmed);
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
              smoother.pushDelta(delta.text, Boolean(delta.reset));
            },
            onResult: () => undefined,
          },
          controller.signal,
        );

        if (!receivedDelta && answer.answer && !controller.signal.aborted) {
          smoother.pushDelta(answer.answer, true);
        }
        if (!controller.signal.aborted) {
          await smoother.waitForDrain(controller.signal);
        }
        if (controller.signal.aborted) return;

        smoother.reset();
        setActiveConversationId(answer.conversation_id);
        if (routeConversationId !== answer.conversation_id) {
          skipNextRouteLoadRef.current = answer.conversation_id;
          void navigate(`/ask/${answer.conversation_id}`, { replace: true });
        }
        setTurns((prev) => [
          ...prev,
          {
            message_id: answer.message_id || undefined,
            question: trimmed,
            response: answer,
            feedback: null,
          },
        ]);
        setPendingQuestion(null);
        setStreamStatus(null);
        if (answer.citations[0] && window.innerWidth >= 1280) {
          selectCitation(answer.citations[0]);
        }

        const persisted = await api<ChatTurn[]>(`/v1/conversations/${answer.conversation_id}`);
        if (persisted.length > 0) {
          setTurns(persisted);
        }
        void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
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
      smoother.reset();
      setBusy(false);
      setPendingQuestion(null);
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
      const payload: { rating: FeedbackRating; reason?: FeedbackReason; comment?: string } = {
        rating,
      };
      if (rating === "down") {
        if (reason) payload.reason = reason;
        if (comment?.trim()) payload.comment = comment.trim();
      }
      const saved = await api<MessageFeedback>(
        `/v1/messages/${messageId}/feedback`,
        json("PUT", payload),
      );
      setTurns((prev) =>
        prev.map((item, idx) => (idx === index ? { ...item, feedback: saved } : item)),
      );
      if (!silent) {
        toast.success(
          rating === "up" ? "Cảm ơn phản hồi tích cực của bạn!" : "Đã lưu góp ý cải thiện.",
        );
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
        lines.push(
          `[${cIndex + 1}] ${citation.title}${meta ? ` (${meta})` : ""} — "${citation.quote}"`,
        );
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
            <SimpleTooltip label="Thu gọn lịch sử">
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 text-muted-foreground"
                aria-label="Thu gọn lịch sử hội thoại"
                onClick={() => setShowDesktopHistory(false)}
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </SimpleTooltip>
          </div>
          <HistoryPanel
            conversations={conversations}
            activeConversationId={activeConversationId}
            search={historySearch}
            onSearchChange={setHistorySearch}
            loading={loadingConversations || loadingConversation}
            onNew={startNewConversation}
            onSelect={openConversation}
            onTogglePin={(item) => void togglePinConversation(item)}
            onRename={renameConversation}
            onRequestDelete={setDeleteConvTarget}
          />
        </aside>
      )}

      {/* Main chatbot column */}
      <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col">
        {/* Top toolbar */}
        <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border/60 bg-background/80 px-3 backdrop-blur-sm sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            {!showDesktopHistory && (
              <Button
                variant="ghost"
                size="sm"
                className="hidden h-8 gap-1.5 px-2.5 text-xs lg:inline-flex"
                onClick={() => {
                  setShowDesktopHistory(true);
                  void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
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

            <Button
              variant="ghost"
              size="sm"
              className="inline-flex h-8 gap-1.5 px-2.5 text-xs lg:hidden"
              onClick={() => {
                setShowMobileHistory(true);
                void queryClient.invalidateQueries({ queryKey: queryKeys.conversations });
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

            <Tabs value={mode} onValueChange={(v) => setMode(v as "chat" | "search")}>
              <TabsList aria-label="Chế độ tra cứu">
                <TabsTrigger value="chat">
                  <MessageSquare className="h-3.5 w-3.5" /> Hỏi đáp
                </TabsTrigger>
                <TabsTrigger value="search">
                  <Search className="h-3.5 w-3.5" /> Tìm kiếm
                </TabsTrigger>
              </TabsList>
            </Tabs>
          </div>

          <div className="flex items-center gap-1.5">
            {mode === "chat" && turns.length > 0 && (
              <SimpleTooltip label="Xuất toàn bộ hội thoại & nguồn ra tệp Markdown">
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-8 gap-1.5 px-2.5 text-xs"
                  onClick={exportConversationMarkdown}
                >
                  <Download className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Xuất .md</span>
                </Button>
              </SimpleTooltip>
            )}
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
        <div className="relative min-h-0 flex-1">
          <div
            ref={scrollAreaRef}
            onScroll={() => {
              const el = scrollAreaRef.current;
              if (!el) return;
              const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
              setShowScrollBottom(dist > 180);
            }}
            className="h-full overflow-y-auto"
          >
          {mode === "chat" ? (
            loadingConversation ? (
              <div className="mx-auto flex min-h-full max-w-3xl items-center justify-center gap-2 px-4 py-12 text-sm text-muted-foreground">
                <Spinner className="text-primary" /> Đang tải nội dung hội thoại…
              </div>
            ) : turns.length === 0 && !pendingQuestion ? (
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

                <div
                  className="mt-5 flex flex-wrap items-center justify-center gap-1.5"
                  role="tablist"
                  aria-label="Mẫu câu hỏi theo phòng ban"
                >
                  {PROMPT_CATEGORIES.map((cat) => {
                    const active = promptCategory === cat.id;
                    return (
                      <button
                        key={cat.id}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => setPromptCategory(cat.id)}
                        className={cn(
                          "cursor-pointer rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                          active
                            ? "border-primary bg-primary-soft text-primary-soft-foreground"
                            : "border-border bg-card text-muted-foreground hover:bg-muted/70 hover:text-foreground",
                        )}
                      >
                        {cat.label}
                      </button>
                    );
                  })}
                </div>

                <div className="mt-4 grid w-full max-w-2xl gap-2.5 text-left sm:grid-cols-2">
                  {starterPrompts.map((sample) => {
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
                  <ChatTurnItem
                    key={getTurnMessageId(turn) || index}
                    turn={turn}
                    index={index}
                    busy={busy}
                    activeFilters={activeFilters}
                    selectedSource={selectedSource}
                    copied={copiedTurnIndex === index}
                    hasMessageId={Boolean(getTurnMessageId(turn))}
                    feedbackSaving={feedbackSaving}
                    isEditingFeedback={feedbackEditorIndex === index}
                    feedbackReason={feedbackReason}
                    feedbackComment={feedbackComment}
                    onClearFiltersAndRetry={(q) => {
                      setFilterState(EMPTY_FILTERS);
                      void runQuery(q, EMPTY_FILTERS);
                    }}
                    onSelectCitation={selectCitation}
                    onCopy={() => void copyTurnAnswer(turn, index)}
                    onRegenerate={(q) => void runQuery(q)}
                    onEditQuestion={(q) => {
                      setQuery(q);
                      setTimeout(() => textareaRef.current?.focus(), 0);
                    }}
                    onThumbUp={() => handleThumbUp(index)}
                    onThumbDown={() => handleThumbDown(index)}
                    onOpenFeedbackEditor={() => {
                      setFeedbackReason(turn.feedback?.reason || "");
                      setFeedbackComment(turn.feedback?.comment || "");
                      setFeedbackEditorIndex(index);
                    }}
                    onCloseFeedbackEditor={() => setFeedbackEditorIndex(null)}
                    onFeedbackReasonChange={setFeedbackReason}
                    onFeedbackCommentChange={setFeedbackComment}
                    onSubmitFeedback={() => {
                      void saveFeedback(index, "down", feedbackReason, feedbackComment).then(() => {
                        setFeedbackEditorIndex(null);
                      });
                    }}
                  />
                ))}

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
                      {smoother.streamingText ? (
                        <div className="min-w-0 flex-1 space-y-2.5">
                          <MarkdownContent content={smoother.streamingText} />
                          <StreamStepper stage={streamStatus?.stage} hasText />
                        </div>
                      ) : (
                        <div className="space-y-2 pt-0.5">
                          <StreamStepper stage={streamStatus?.stage} hasText={false} />
                          <div className="flex items-center gap-2 text-xs text-muted-foreground">
                            <Spinner className="h-3.5 w-3.5 text-primary" />
                            <span>
                              {streamStatus?.stage === "generating"
                                ? "Đang tổng hợp câu trả lời từ các đoạn tài liệu liên quan…"
                                : "Đang lọc dữ liệu & truy xuất thông tin…"}
                            </span>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )}

                <div ref={bottomRef} className="h-2" />
              </div>
            )
          ) : (
            <SearchResultsView
              hits={hits}
              lastQuery={lastQuery}
              activeFilters={activeFilters}
              selectedSource={selectedSource}
              onSelectHit={selectHit}
              onClearFiltersAndRetry={() => {
                setFilterState(EMPTY_FILTERS);
                void runQuery(lastQuery, EMPTY_FILTERS);
              }}
            />
          )}
          </div>

          {showScrollBottom && mode === "chat" && (turns.length > 0 || pendingQuestion) && (
            <button
              type="button"
              onClick={() => bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" })}
              aria-label="Cuộn xuống tin nhắn mới nhất"
              className="absolute bottom-3 left-1/2 z-10 inline-flex -translate-x-1/2 cursor-pointer items-center gap-1.5 rounded-full border border-border bg-card/95 px-3 py-1.5 text-xs font-medium text-foreground shadow-pop backdrop-blur-sm transition-colors hover:border-primary/50 hover:text-primary"
            >
              <ArrowDown className="h-3.5 w-3.5" />
              Xuống cuối
            </button>
          )}
        </div>

        {/* Bottom-anchored composer */}
        <div className="shrink-0 bg-gradient-to-t from-background via-background to-background/85 px-3 pb-3 pt-2 sm:px-6">
          <div className="mx-auto w-full max-w-3xl space-y-2">
            {error && (
              <div className="flex flex-wrap items-center gap-2">
                <ErrorAlert error={error} className="flex-1" />
                {lastFailedQuery && !busy && (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void runQuery(lastFailedQuery)}
                  >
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
              <div className="overflow-hidden rounded-2xl border border-border bg-card shadow-pop">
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
                      if (next) {
                        void queryClient.invalidateQueries({ queryKey: queryKeys.documentsFacets });
                      }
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
                    <SimpleTooltip label="Dừng tạo câu trả lời">
                      <Button
                        type="button"
                        variant="destructive"
                        size="icon"
                        className="h-8 w-8 rounded-full"
                        aria-label="Dừng tạo câu trả lời"
                        onClick={stopStreaming}
                      >
                        <Square className="h-3.5 w-3.5 fill-current" />
                      </Button>
                    </SimpleTooltip>
                  ) : (
                    <SimpleTooltip label={mode === "chat" ? "Gửi (Enter)" : "Tìm kiếm (Enter)"}>
                      <Button
                        type="submit"
                        size="icon"
                        className="h-8 w-8 rounded-full"
                        disabled={busy || !query.trim()}
                        aria-label={mode === "chat" ? "Gửi câu hỏi" : "Tìm kiếm"}
                      >
                        {busy ? (
                          <Spinner className="h-3.5 w-3.5" />
                        ) : (
                          <ArrowUp className="h-4 w-4" />
                        )}
                      </Button>
                    </SimpleTooltip>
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
          <HistoryPanel
            conversations={conversations}
            activeConversationId={activeConversationId}
            search={historySearch}
            onSearchChange={setHistorySearch}
            loading={loadingConversations || loadingConversation}
            inSheet
            onNew={startNewConversation}
            onSelect={openConversation}
            onTogglePin={(item) => void togglePinConversation(item)}
            onRename={renameConversation}
            onRequestDelete={setDeleteConvTarget}
          />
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

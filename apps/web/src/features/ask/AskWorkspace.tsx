import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  ArrowRight,
  BookOpen,
  Check,
  Copy,
  FileText,
  History,
  MessageSquare,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Square,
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
  Hit,
  QueryFilters,
  SourceSelection,
  StreamStatus,
} from "@/lib/types";
import { cn, errorMessage, sourceMeta } from "@/lib/utils";
import { MarkdownContent } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Sheet } from "@/components/ui/sheet";
import { useToast } from "@/components/ui/toast";
import { ActiveFilterPills, countActiveFilters, EMPTY_FILTERS, FilterBar, type FilterState } from "./FilterBar";
import { SourcePreviewPane } from "./SourcePreviewPane";

const SAMPLE_PROMPTS = [
  "Thời hạn duyệt yêu cầu mua hàng là bao lâu?",
  "Chính sách bảo mật dữ liệu nội bộ quy định gì?",
  "Quy trình xử lý sự cố VPN cho nhân viên mới?",
];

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

export function AskWorkspace({ resetSignal }: { resetSignal?: number }) {
  const [mode, setMode] = useState<"chat" | "search">("chat");
  const [query, setQuery] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [streamStatus, setStreamStatus] = useState<StreamStatus | null>(null);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [showFilters, setShowFilters] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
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
  const [deleteConvTarget, setDeleteConvTarget] = useState<ConversationSummary | null>(null);
  const toast = useToast();

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const loadFilterOptions = () => {
    void Promise.all([
      api<DocumentRow[]>("/v1/documents?limit=200").then((items) =>
        setDocs(items.filter((item) => item.active_version_id)),
      ),
      api<Facets>("/v1/documents/facets").then(setFacets),
    ]).catch(() => undefined);
  };

  const loadConversations = () => {
    void api<ConversationSummary[]>("/v1/conversations")
      .then(setConversations)
      .catch(() => undefined);
  };

  useEffect(() => {
    loadFilterOptions();
    loadConversations();
  }, []);

  useEffect(() => {
    if (resetSignal && resetSignal > 0) {
      startNewConversation();
    }
  }, [resetSignal]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length, pendingQuestion, streamStatus]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [query]);

  const activeFilters = countActiveFilters(filterState);

  function startNewConversation() {
    abortRef.current?.abort();
    setTurns([]);
    setActiveConversationId(null);
    setHits(null);
    setPendingQuestion(null);
    setStreamStatus(null);
    setSelectedSource(null);
    setError("");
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
      setShowHistory(false);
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
    setBusy(false);
    setPendingQuestion(null);
    setStreamStatus(null);
  }

  async function runQuery(text: string) {
    const trimmed = text.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError("");
    const filters = toApiFilters(filterState);

    try {
      if (mode === "chat") {
        const conversation_id = activeConversationId || turns.at(-1)?.response.conversation_id;
        setPendingQuestion(trimmed);
        setStreamStatus({ stage: "retrieving" });
        setQuery("");
        const controller = new AbortController();
        abortRef.current = controller;

        const answer = await streamChat(
          { question: trimmed, conversation_id, filters },
          {
            onStatus: setStreamStatus,
            onResult: (result) => {
              setActiveConversationId(result.conversation_id);
              setTurns((prev) => [...prev, { question: trimmed, response: result }]);
              setPendingQuestion(null);
              setStreamStatus(null);
              if (result.citations[0] && window.innerWidth >= 1280) {
                selectCitation(result.citations[0]);
              }
            },
          },
          controller.signal,
        );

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
      setError(errorMessage(caught));
    } finally {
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

  function selectCitation(citation: Citation) {
    setSelectedSource({
      title: citation.title,
      url: citation.url,
      page: citation.page,
      page_end: citation.page_end,
      headings: citation.headings,
      quote: citation.quote,
    });
  }

  function selectHit(hit: Hit) {
    setSelectedSource({
      title: hit.title,
      url: `/v1/documents/${hit.document_id}/versions/${hit.version_id}/content`,
      page: hit.page,
      page_end: hit.page_end,
      headings: hit.headings,
      quote: hit.text,
      score: hit.score,
    });
  }

  return (
    <div
      className={cn(
        "grid items-start gap-5",
        selectedSource ? "xl:grid-cols-[minmax(0,1fr)_400px]" : "grid-cols-1",
      )}
    >
      <div className="flex min-w-0 flex-col gap-4">
        <Card className="p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div
              className="inline-flex rounded-lg bg-muted p-1"
              role="group"
              aria-label="Chế độ tra cứu"
            >
              <button
                type="button"
                aria-pressed={mode === "chat"}
                onClick={() => setMode("chat")}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                  mode === "chat"
                    ? "bg-card text-foreground shadow-2xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <MessageSquare className="h-3.5 w-3.5" /> Hỏi đáp AI
              </button>
              <button
                type="button"
                aria-pressed={mode === "search"}
                onClick={() => setMode("search")}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                  mode === "search"
                    ? "bg-card text-foreground shadow-2xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Search className="h-3.5 w-3.5" /> Tìm đoạn gốc
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setShowHistory(true);
                  loadConversations();
                }}
              >
                <History className="h-3.5 w-3.5" />
                Lịch sử
                {conversations.length > 0 && (
                  <span className="ml-0.5 text-[11px] text-muted-foreground">({conversations.length})</span>
                )}
              </Button>
              <Button
                variant={showFilters || activeFilters > 0 ? "secondary" : "outline"}
                size="sm"
                aria-expanded={showFilters}
                onClick={() => {
                  const next = !showFilters;
                  setShowFilters(next);
                  if (next) loadFilterOptions();
                }}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                Bộ lọc
                {activeFilters > 0 && (
                  <span className="ml-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-semibold text-primary-foreground">
                    {activeFilters}
                  </span>
                )}
              </Button>
              {activeFilters > 0 && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setFilterState(EMPTY_FILTERS)}
                >
                  <X className="h-3.5 w-3.5" /> Xóa lọc
                </Button>
              )}
              {(turns.length > 0 || hits !== null) && (
                <Button variant="outline" size="sm" onClick={startNewConversation}>
                  <Plus className="h-3.5 w-3.5" /> Phiên mới
                </Button>
              )}
            </div>
          </div>

          {!showFilters && activeFilters > 0 && (
            <ActiveFilterPills
              docs={docs}
              value={filterState}
              onChange={setFilterState}
            />
          )}

          {showFilters && (
            <div className="mt-4">
              <FilterBar
                docs={docs}
                facets={facets}
                value={filterState}
                onChange={setFilterState}
              />
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-end">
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
                  ? "Đặt câu hỏi về tài liệu nội bộ… (Enter để gửi, Shift+Enter xuống dòng)"
                  : "Nhập từ khóa hoặc cụm từ để tìm chính xác trong tài liệu…"
              }
              className="min-h-11 max-h-40 flex-1 resize-none rounded-xl border border-input bg-background px-4 py-2.5 text-sm leading-6 text-foreground placeholder:text-muted-foreground/75 focus-visible:outline-2 focus-visible:outline-ring"
            />
            {busy && mode === "chat" ? (
              <Button variant="destructive" size="lg" className="h-11" onClick={stopStreaming}>
                <Square className="h-3.5 w-3.5 fill-current" /> Dừng
              </Button>
            ) : (
              <Button
                type="submit"
                size="lg"
                className="h-11 px-5"
                disabled={busy || !query.trim()}
              >
                {busy ? <Spinner /> : null}
                {busy ? "Đang xử lý" : mode === "chat" ? "Hỏi ngay" : "Tìm kiếm"}
                {!busy && <ArrowRight className="h-4 w-4" />}
              </Button>
            )}
          </form>

          {error && <ErrorAlert error={error} className="mt-3" />}
        </Card>

        {mode === "chat" && (
          <div className="space-y-4">
            {turns.length === 0 && !pendingQuestion ? (
              <EmptyState
                icon={<Sparkles className="h-5 w-5" />}
                title="Tra cứu có trích dẫn từ kho tri thức nội bộ"
                description="Mọi câu trả lời đều bám sát tài liệu bạn được phép đọc và đính kèm trích dẫn đối chiếu từng trang."
                action={
                  <div className="mt-2 flex flex-wrap justify-center gap-2">
                    {SAMPLE_PROMPTS.map((sample) => (
                      <button
                        key={sample}
                        type="button"
                        onClick={() => void runQuery(sample)}
                        className="cursor-pointer rounded-full border border-border bg-card px-3 py-1.5 text-xs text-muted-foreground transition-colors hover:border-primary/40 hover:bg-accent/60 hover:text-foreground"
                      >
                        {sample}
                      </button>
                    ))}
                  </div>
                }
              />
            ) : (
              <>
                {turns.map((turn, index) => (
                  <Card key={index} className="overflow-hidden">
                    <div className="border-b border-border/70 bg-muted/35 px-5 py-3.5">
                      <div className="flex items-start gap-2.5">
                        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary text-[11px] font-semibold text-primary-foreground">
                          B
                        </span>
                        <p className="text-sm font-medium leading-relaxed">{turn.question}</p>
                      </div>
                    </div>
                    <div className="space-y-4 p-5">
                      <div className="flex items-start gap-2.5">
                        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent text-accent-foreground">
                          <Sparkles className="h-3.5 w-3.5" />
                        </span>
                        <div className="min-w-0 flex-1 space-y-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              {turn.response.status === "insufficient_evidence" && (
                                <Badge variant="warning">Không đủ bằng chứng trong phạm vi lọc</Badge>
                              )}
                              {turn.response.status === "chitchat" && (
                                <Badge variant="secondary">Giao tiếp nhanh</Badge>
                              )}
                            </div>
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-7 px-2 text-xs"
                              onClick={() => void copyTurnAnswer(turn, index)}
                            >
                              {copiedTurnIndex === index ? (
                                <>
                                  <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                                  Đã sao chép
                                </>
                              ) : (
                                <>
                                  <Copy className="h-3.5 w-3.5" />
                                  Sao chép
                                </>
                              )}
                            </Button>
                          </div>
                          <MarkdownContent content={turn.response.answer} />
                        </div>
                      </div>

                      {turn.response.citations.length > 0 && (
                        <div className="space-y-2 border-t border-border/70 pt-3.5">
                          <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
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
                                    "flex cursor-pointer items-start gap-2.5 rounded-lg border p-3 text-left transition-colors",
                                    active
                                      ? "border-primary bg-accent/70"
                                      : "border-border bg-muted/30 hover:border-primary/40 hover:bg-muted/60",
                                  )}
                                >
                                  <FileText className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                                  <span className="min-w-0 flex-1">
                                    <strong className="block truncate text-xs font-semibold text-foreground">
                                      [{cIndex + 1}] {citation.title}
                                    </strong>
                                    {meta && (
                                      <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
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
                    </div>
                  </Card>
                ))}

                {pendingQuestion && (
                  <Card className="overflow-hidden">
                    <div className="border-b border-border/70 bg-muted/35 px-5 py-3.5">
                      <div className="flex items-start gap-2.5">
                        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary text-[11px] font-semibold text-primary-foreground">
                          B
                        </span>
                        <p className="text-sm font-medium">{pendingQuestion}</p>
                      </div>
                    </div>
                    <div className="flex items-center gap-3 p-5 text-sm text-muted-foreground">
                      <Spinner className="text-primary" />
                      <span>
                        {streamStatus?.stage === "generating"
                          ? `Đang tổng hợp câu trả lời từ ${streamStatus.candidates} đoạn tài liệu liên quan…`
                          : "Đang lọc metadata & truy xuất dense vector + BM25…"}
                      </span>
                    </div>
                  </Card>
                )}
                <div ref={bottomRef} />
              </>
            )}
          </div>
        )}

        {mode === "search" && (
          <div className="space-y-3">
            {hits === null ? (
              <EmptyState
                icon={<Search className="h-5 w-5" />}
                title="Tìm kiếm ngữ nghĩa & từ khóa (Hybrid)"
                description="Kết hợp dense vector và BM25 trong phạm vi quyền đọc và bộ lọc metadata bạn chọn."
              />
            ) : hits.length === 0 ? (
              <EmptyState
                icon={<BookOpen className="h-5 w-5" />}
                title="Không có kết quả phù hợp"
                description="Thử mở rộng bộ lọc metadata hoặc kiểm tra lại từ khóa tìm kiếm."
              />
            ) : (
              hits.map((hit, idx) => {
                const active =
                  selectedSource?.title === hit.title && selectedSource?.quote === hit.text;
                const meta = sourceMeta(hit.page, hit.page_end, hit.headings);
                return (
                  <Card
                    key={hit.chunk_id}
                    className={cn(
                      "cursor-pointer p-4 transition-colors hover:border-primary/40",
                      active && "border-primary bg-accent/35",
                    )}
                    onClick={() => selectHit(hit)}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        <FileText className="h-4 w-4 shrink-0 text-primary" />
                        <span className="truncate text-sm font-semibold">
                          #{idx + 1} · {hit.title}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {meta && <Badge variant="secondary">{meta}</Badge>}
                        {typeof hit.score === "number" && (
                          <Badge variant="default">{hit.score.toFixed(2)}</Badge>
                        )}
                      </div>
                    </div>
                    <p className="mt-2.5 line-clamp-4 text-sm leading-relaxed text-muted-foreground whitespace-pre-line">
                      {hit.text}
                    </p>
                  </Card>
                );
              })
            )}
          </div>
        )}
      </div>

      {/* Desktop sticky split-pane preview */}
      {selectedSource && (
        <div className="hidden xl:sticky xl:top-20 xl:block xl:h-[calc(100vh-6.5rem)]">
          <SourcePreviewPane
            selection={selectedSource}
            onClose={() => setSelectedSource(null)}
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
            />
          )}
        </Sheet>
      </div>

      {/* Conversation history sheet */}
      <Sheet
        open={showHistory}
        onClose={() => setShowHistory(false)}
        title="Lịch sử hội thoại"
        description="Các cuộc trò chuyện gần đây của bạn (tự động ẩn nội dung đã bị thu hồi quyền)."
      >
        <div className="space-y-3">
          <Button
            variant="outline"
            size="sm"
            className="w-full"
            onClick={() => {
              startNewConversation();
              setShowHistory(false);
            }}
          >
            <Plus className="h-3.5 w-3.5" /> Bắt đầu cuộc hội thoại mới
          </Button>
          {loadingHistory ? (
            <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
              <Spinner /> Đang tải hội thoại…
            </div>
          ) : conversations.length === 0 ? (
            <EmptyState
              icon={<History className="h-5 w-5" />}
              title="Chưa có lịch sử"
              description="Các câu hỏi bạn đặt ở chế độ Hỏi đáp AI sẽ được lưu tại đây."
            />
          ) : (
            <div className="space-y-2">
              {conversations.map((item) => {
                const isActive = item.id === activeConversationId;
                return (
                  <div
                    key={item.id}
                    className={cn(
                      "group flex items-start justify-between gap-2 rounded-xl border p-3 transition-colors",
                      isActive
                        ? "border-primary bg-accent/60"
                        : "border-border bg-card hover:border-primary/40 hover:bg-muted/40",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => void openConversation(item.id)}
                      className="min-w-0 flex-1 cursor-pointer text-left"
                    >
                      <p className="line-clamp-2 text-sm font-medium text-foreground">{item.title}</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {item.message_count} lượt hỏi · {new Date(item.updated_at).toLocaleString("vi-VN")}
                      </p>
                    </button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7 shrink-0 text-muted-foreground hover:bg-red-500/10 hover:text-red-600"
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
      </Sheet>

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

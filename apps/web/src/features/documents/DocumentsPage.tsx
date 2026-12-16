import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  FileText,
  FolderOpen,
  History,
  RefreshCw,
  Search,
  Share2,
  Tag,
  Trash2,
  Upload,
  X,
  XCircle,
} from "lucide-react";
import { api, apiWithHeaders, json, openSource } from "@/lib/api";
import type { DocumentRow, DocumentSummary, DocumentVersionRow, TenantDirectory } from "@/lib/types";
import {
  cn,
  documentExtensions,
  errorMessage,
  formatDocumentCategory,
  formatMediaType,
  formatRole,
  splitCsv,
  toggleItem,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { Sheet } from "@/components/ui/sheet";
import { useToast } from "@/components/ui/toast";

const PAGE_SIZE = 25;

const DOCUMENT_CATEGORIES = [
  "academic",
  "business",
  "finance",
  "legal",
  "policy",
  "technical",
] as const;

type UploadQueueItem = {
  id: string;
  name: string;
  status: "pending" | "uploading" | "done" | "error";
  detail?: string;
};

export function DocumentsPage({ currentMemberId }: { currentMemberId?: string }) {
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState<DocumentSummary>({
    total: 0,
    ready: 0,
    processing: 0,
    queued: 0,
    failed: 0,
  });
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [dragging, setDragging] = useState(false);
  const [uploadQueue, setUploadQueue] = useState<UploadQueueItem[]>([]);
  const clearQueueTimerRef = useRef<number | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");

  const [sheetDoc, setSheetDoc] = useState<{ doc: DocumentRow; mode: "meta" | "acl" | "versions" } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DocumentRow | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [bulkMetaOpen, setBulkMetaOpen] = useState(false);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [bulkMetaDraft, setBulkMetaDraft] = useState({ category: "", tags: "", effective_date: "" });
  const [metaDraft, setMetaDraft] = useState({ title: "", category: "", tags: "", effective_date: "" });
  const [versionsList, setVersionsList] = useState<DocumentVersionRow[]>([]);
  const [loadingVersions, setLoadingVersions] = useState(false);
  const [aclDepartments, setAclDepartments] = useState<string[]>([]);
  const [aclMembers, setAclMembers] = useState<string[]>([]);
  const [directory, setDirectory] = useState<TenantDirectory | null>(null);
  const [memberSearch, setMemberSearch] = useState("");
  const toast = useToast();

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchTerm.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(timer);
  }, [searchTerm]);

  const load = useCallback(
    async (pageOffset = offset, q = debouncedSearch, status = statusFilter) => {
      const params = new URLSearchParams({
        offset: String(pageOffset),
        limit: String(PAGE_SIZE),
      });
      if (q) params.set("q", q);
      if (status && status !== "all") params.set("status", status);
      const [{ data, headers }, summaryData] = await Promise.all([
        apiWithHeaders<DocumentRow[]>(`/v1/documents?${params.toString()}`),
        api<DocumentSummary>("/v1/documents/summary"),
      ]);
      setDocuments(data);
      setSummary(summaryData);
      setTotal(Number(headers.get("X-Total-Count") ?? data.length));
      setLoading(false);
    },
    [offset, debouncedSearch, statusFilter],
  );

  const hasPendingIngest = summary.queued > 0 || summary.processing > 0;

  useEffect(() => {
    void load(offset).catch((e) => {
      setError(errorMessage(e));
      setLoading(false);
    });
  }, [load, offset]);

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void load(offset).catch(() => undefined);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    if (!hasPendingIngest) {
      return () => document.removeEventListener("visibilitychange", onVisible);
    }
    const timer = setInterval(onVisible, 3000);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [hasPendingIngest, load, offset]);

  async function runAction(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleRefresh() {
    if (refreshing) return;
    setRefreshing(true);
    setError("");
    const started = Date.now();
    try {
      await Promise.all([
        load(offset),
        directory ? api<TenantDirectory>("/v1/directory").then(setDirectory).catch(() => undefined) : Promise.resolve(),
      ]);
      const elapsed = Date.now() - started;
      if (elapsed < 300) {
        await new Promise((resolve) => setTimeout(resolve, 300 - elapsed));
      }
      toast.info("Đã làm mới danh sách tài liệu.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    return () => {
      if (clearQueueTimerRef.current !== null) {
        window.clearTimeout(clearQueueTimerRef.current);
      }
    };
  }, []);

  async function uploadSingle(file: File, path: string) {
    const body = new FormData();
    body.set("file", file);
    await api(path, { method: "POST", body });
  }

  async function uploadBatch(files: File[]) {
    if (files.length === 0) return;
    if (clearQueueTimerRef.current !== null) {
      window.clearTimeout(clearQueueTimerRef.current);
      clearQueueTimerRef.current = null;
    }
    setBusy(true);
    setError("");
    const initial: UploadQueueItem[] = files.map((file, idx) => ({
      id: `${file.name}-${idx}-${Date.now()}`,
      name: file.name,
      status: "pending",
    }));
    setUploadQueue(initial);
    let succeeded = 0;

    for (let idx = 0; idx < files.length; idx += 1) {
      const file = files[idx];
      const itemId = initial[idx].id;
      setUploadQueue((prev) =>
        prev.map((item) => (item.id === itemId ? { ...item, status: "uploading" } : item)),
      );
      try {
        await uploadSingle(file, "/v1/documents");
        succeeded += 1;
        setUploadQueue((prev) =>
          prev.map((item) => (item.id === itemId ? { ...item, status: "done" } : item)),
        );
      } catch (caught) {
        const reason = errorMessage(caught);
        setUploadQueue((prev) =>
          prev.map((item) => (item.id === itemId ? { ...item, status: "error", detail: reason } : item)),
        );
      }
    }

    if (succeeded > 0) {
      setOffset(0);
      await load(0).catch(() => undefined);
      toast.success(
        succeeded === files.length
          ? `Đã tải lên ${succeeded} tài liệu và đưa vào hàng đợi lập chỉ mục.`
          : `Đã tải lên ${succeeded}/${files.length} tài liệu.`,
      );
      if (succeeded === files.length) {
        clearQueueTimerRef.current = window.setTimeout(() => {
          setUploadQueue([]);
          clearQueueTimerRef.current = null;
        }, 1000);
      }
    } else {
      toast.error("Không thể tải lên tệp nào. Vui lòng kiểm tra chi tiết lỗi.");
    }
    setBusy(false);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    const files = Array.from(event.dataTransfer.files || []);
    if (files.length > 0 && !busy) {
      void uploadBatch(files);
    }
  }

  function openMetaSheet(doc: DocumentRow) {
    setMetaDraft({
      title: doc.title,
      category: doc.category || "",
      tags: doc.tags?.join(", ") || "",
      effective_date: doc.effective_date || "",
    });
    setSheetDoc({ doc, mode: "meta" });
  }

  function openVersionsSheet(doc: DocumentRow) {
    setSheetDoc({ doc, mode: "versions" });
    setVersionsList([]);
    setLoadingVersions(true);
    void api<DocumentVersionRow[]>(`/v1/documents/${doc.id}/versions`)
      .then(setVersionsList)
      .catch((e) => toast.error(errorMessage(e)))
      .finally(() => setLoadingVersions(false));
  }

  function openAclSheet(doc: DocumentRow) {
    const excluded = new Set([currentMemberId, doc.owner_id].filter(Boolean));
    setAclDepartments(doc.acl?.departments || []);
    setAclMembers((doc.acl?.members || []).filter((id) => !excluded.has(id)));
    setMemberSearch("");
    setSheetDoc({ doc, mode: "acl" });
    if (!directory) {
      void api<TenantDirectory>("/v1/directory")
        .then(setDirectory)
        .catch(() => undefined);
    }
  }

  const filteredDocs = documents;
  const hasActiveSearch = Boolean(debouncedSearch || statusFilter !== "all");
  const manageableIdsOnPage = filteredDocs.filter((doc) => doc.can_manage).map((doc) => doc.id);
  const allPageSelected =
    manageableIdsOnPage.length > 0 && manageableIdsOnPage.every((id) => selectedIds.includes(id));

  function toggleSelectAllPage() {
    if (allPageSelected) {
      setSelectedIds((prev) => prev.filter((id) => !manageableIdsOnPage.includes(id)));
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...manageableIdsOnPage])));
    }
  }

  async function applyBulkMetadata() {
    if (selectedIds.length === 0) return;
    setBusy(true);
    setError("");
    let ok = 0;
    let failed = 0;
    const payload = {
      category: bulkMetaDraft.category.trim() || null,
      tags: splitCsv(bulkMetaDraft.tags),
      effective_date: bulkMetaDraft.effective_date || null,
    };
    for (const id of selectedIds) {
      try {
        await api(`/v1/documents/${id}/metadata`, json("PATCH", payload));
        ok += 1;
      } catch {
        failed += 1;
      }
    }
    setBulkMetaOpen(false);
    setBulkMetaDraft({ category: "", tags: "", effective_date: "" });
    setSelectedIds([]);
    await load(offset).catch(() => undefined);
    setBusy(false);
    if (failed === 0) {
      toast.success(`Đã cập nhật metadata cho ${ok} tài liệu.`);
    } else {
      toast.info(`Đã cập nhật ${ok} tài liệu (${failed} tài liệu không thể sửa).`);
    }
  }

  async function applyBulkDelete() {
    if (selectedIds.length === 0) return;
    setBusy(true);
    setError("");
    let ok = 0;
    let failed = 0;
    for (const id of selectedIds) {
      try {
        await api(`/v1/documents/${id}`, { method: "DELETE" });
        ok += 1;
      } catch {
        failed += 1;
      }
    }
    setBulkDeleteOpen(false);
    setSelectedIds([]);
    await load(offset).catch(() => undefined);
    setBusy(false);
    if (failed === 0) {
      toast.success(`Đã xóa ${ok} tài liệu.`);
    } else {
      toast.info(`Đã xóa ${ok} tài liệu (${failed} tài liệu không thể xóa).`);
    }
  }

  return (
    <div className="space-y-5">
      {/* KPI strip (clickable status filters across ALL readable documents) */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <button
          type="button"
          onClick={() => {
            setStatusFilter("all");
            setOffset(0);
          }}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-primary/40",
            statusFilter === "all" ? "border-primary ring-2 ring-primary/15" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Tổng tài liệu</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-foreground">{summary.total}</p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary-soft text-primary">
            <FolderOpen className="h-5 w-5" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            setStatusFilter(statusFilter === "ready" ? "all" : "ready");
            setOffset(0);
          }}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-success/50",
            statusFilter === "ready" ? "border-success ring-2 ring-success/20" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Sẵn sàng tra cứu</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-success">{summary.ready}</p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-success/12 text-success">
            <CheckCircle2 className="h-5 w-5" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            setStatusFilter(statusFilter === "processing" ? "all" : "processing");
            setOffset(0);
          }}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-info/50",
            statusFilter === "processing" || statusFilter === "queued"
              ? "border-info ring-2 ring-info/20"
              : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Đang xử lý / chờ</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-info">
              {summary.processing + summary.queued}
            </p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-info/12 text-info">
            <Clock className="h-5 w-5" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            setStatusFilter(statusFilter === "failed" ? "all" : "failed");
            setOffset(0);
          }}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-danger/50",
            statusFilter === "failed" ? "border-danger ring-2 ring-danger/20" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Cần xử lý lỗi</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-danger">{summary.failed}</p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-danger/12 text-danger">
            <AlertTriangle className="h-5 w-5" />
          </span>
        </button>
      </div>

      {/* Drag & drop upload */}
      <Card
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
            setDragging(false);
          }
        }}
        onDrop={handleDrop}
        className={cn(
          "transition-colors",
          dragging && "border-primary bg-primary-soft/50 ring-2 ring-primary/25",
        )}
      >
        <div className="flex flex-col justify-between gap-4 p-5 sm:flex-row sm:items-center">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary-soft text-primary">
              <Upload className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold">Tải lên tài liệu mới</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Kéo thả một hoặc nhiều tệp vào đây · Hỗ trợ PDF, DOCX, TXT, MD, HTML (tối đa 20 MB/tệp)
              </p>
            </div>
          </div>
          <label
            className={cn(
              "inline-flex h-9 shrink-0 cursor-pointer items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground shadow-xs transition-opacity hover:opacity-92",
              busy && "pointer-events-none opacity-50",
            )}
          >
            {busy ? <Spinner /> : <Upload className="h-4 w-4" />}
            Chọn tệp
            <input
              type="file"
              multiple
              className="sr-only"
              accept={documentExtensions}
              disabled={busy}
              onChange={(e) => {
                const files = Array.from(e.target.files || []);
                if (files.length > 0) void uploadBatch(files);
                e.target.value = "";
              }}
            />
          </label>
        </div>

        {uploadQueue.length > 0 && (() => {
          const completed = uploadQueue.filter((item) => item.status === "done" || item.status === "error").length;
          const pct = Math.round((completed / uploadQueue.length) * 100);
          return (
            <div className="space-y-2.5 border-t border-border px-5 py-3.5">
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium text-foreground">
                  Tiến trình tải lên: {completed}/{uploadQueue.length} tệp ({pct}%)
                </span>
                {!busy && (
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6"
                    aria-label="Ẩn tiến trình tải lên"
                    onClick={() => setUploadQueue([])}
                  >
                    <X className="h-3.5 w-3.5" />
                  </Button>
                )}
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-primary transition-[width] duration-200"
                  style={{ width: `${pct}%` }}
                />
              </div>
              <div className="max-h-36 space-y-1 overflow-y-auto text-xs">
                {uploadQueue.map((item) => (
                  <div key={item.id} className="flex items-center justify-between gap-2">
                    <span className="flex min-w-0 items-center gap-1.5">
                      {item.status === "uploading" && <Spinner className="h-3.5 w-3.5 shrink-0 text-primary" />}
                      {item.status === "done" && <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-success" />}
                      {item.status === "error" && <XCircle className="h-3.5 w-3.5 shrink-0 text-danger" />}
                      {item.status === "pending" && <span className="h-3.5 w-3.5 shrink-0 rounded-full border border-border" />}
                      <span className="truncate font-medium">{item.name}</span>
                    </span>
                    {item.detail && (
                      <span className="truncate text-danger">{item.detail}</span>
                    )}
                  </div>
                ))}
              </div>
            </div>
          );
        })()}
      </Card>

      <ErrorAlert error={error} />

      {/* Table toolbar & records */}
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
          <div className="relative min-w-[220px] flex-1 max-w-sm">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              placeholder="Tìm theo tiêu đề, phân loại, thẻ…"
              className="pl-9"
            />
          </div>
          <div className="flex items-center gap-2">
            <Select
              aria-label="Lọc trạng thái"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              className="w-40"
            >
              <option value="all">Tất cả trạng thái</option>
              <option value="ready">Sẵn sàng</option>
              <option value="processing">Đang xử lý</option>
              <option value="queued">Đang chờ</option>
              <option value="failed">Lỗi</option>
            </Select>
            <Button
              variant="outline"
              size="sm"
              disabled={refreshing}
              onClick={() => void handleRefresh()}
              title="Làm mới danh sách"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", (refreshing || hasPendingIngest) && "animate-spin")} />
              <span className="hidden sm:inline">{refreshing ? "Đang tải…" : "Làm mới"}</span>
            </Button>
          </div>
        </div>

        {loading ? (
          <div className="flex items-center justify-center gap-2 py-14 text-sm text-muted-foreground">
            <Spinner /> Đang tải thư viện tài liệu…
          </div>
        ) : filteredDocs.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<FileText className="h-5 w-5" />}
              title={!hasActiveSearch ? "Chưa có tài liệu nào" : "Không có tài liệu khớp bộ lọc"}
              description={
                !hasActiveSearch
                  ? "Tải lên tài liệu đầu tiên để lập chỉ mục tìm kiếm hybrid (dense vector + BM25)."
                  : "Thử xóa từ khóa tìm kiếm hoặc chọn trạng thái khác."
              }
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-border bg-muted/40 text-xs font-medium text-muted-foreground">
                <tr>
                  <th className="w-10 px-4 py-3">
                    {manageableIdsOnPage.length > 0 && (
                      <input
                        type="checkbox"
                        aria-label="Chọn tất cả tài liệu trang này"
                        checked={allPageSelected}
                        onChange={toggleSelectAllPage}
                        className="h-4 w-4 accent-primary"
                      />
                    )}
                  </th>
                  <th className="px-4 py-3">Tài liệu</th>
                  <th className="px-4 py-3">Trạng thái</th>
                  <th className="px-4 py-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {filteredDocs.map((doc) => (
                  <tr
                    key={doc.id}
                    className={cn(
                      "transition-colors hover:bg-muted/30",
                      selectedIds.includes(doc.id) && "bg-accent/35",
                    )}
                  >
                    <td className="w-10 px-4 py-3.5 align-top">
                      {doc.can_manage && (
                        <input
                          type="checkbox"
                          aria-label={`Chọn ${doc.title}`}
                          checked={selectedIds.includes(doc.id)}
                          onChange={() => setSelectedIds((prev) => toggleItem(prev, doc.id))}
                          className="mt-0.5 h-4 w-4 accent-primary"
                        />
                      )}
                    </td>
                    <td className="px-4 py-3.5 align-top">
                      <div className="flex items-start gap-2.5">
                        <FileText className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                        <div className="min-w-0">
                          <div className="font-medium text-foreground break-words">{doc.title}</div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                            <Badge variant="outline">
                              {formatMediaType(doc.media_type)}
                            </Badge>
                            {doc.source_id && (
                              <Badge variant="info">
                                nguồn: {doc.source_id}
                              </Badge>
                            )}
                            {doc.category && (
                              <Badge variant="default">
                                {formatDocumentCategory(doc.category)}
                              </Badge>
                            )}
                            {doc.effective_date && (
                              <Badge variant="outline">
                                {doc.effective_date}
                              </Badge>
                            )}
                            {doc.tags?.map((tag) => (
                              <Badge key={tag} variant="secondary">
                                #{tag}
                              </Badge>
                            ))}
                          </div>
                          {doc.error && (
                            <p className="mt-1.5 text-xs text-danger">{doc.error}</p>
                          )}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <StatusBadge value={doc.status} />
                    </td>
                    <td className="px-4 py-3.5 align-top">
                      <div className="flex flex-wrap items-center justify-end gap-1.5">
                        {doc.active_version_id && (
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() =>
                              void runAction(() =>
                                openSource(
                                  `/v1/documents/${doc.id}/versions/${doc.active_version_id}/content`,
                                  doc.title,
                                  null,
                                ),
                              )
                            }
                          >
                            Mở <ArrowUpRight className="h-3.5 w-3.5" />
                          </Button>
                        )}
                        <Button variant="ghost" size="sm" onClick={() => openVersionsSheet(doc)}>
                          <History className="h-3.5 w-3.5" /> Lịch sử
                        </Button>
                        {doc.can_manage && (
                          <>
                            <label
                              className={cn(
                                "inline-flex h-8 cursor-pointer items-center justify-center rounded-lg border border-border bg-card px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted/70",
                                busy && "pointer-events-none opacity-50",
                              )}
                            >
                              Cập nhật
                              <input
                                type="file"
                                className="sr-only"
                                accept={documentExtensions}
                                disabled={busy}
                                  onChange={(e) => {
                                  const file = e.target.files?.[0];
                                  if (file) {
                                    void runAction(async () => {
                                      await uploadSingle(file, `/v1/documents/${doc.id}/versions`);
                                      setOffset(0);
                                      await load(0);
                                      toast.success(`Đã cập nhật phiên bản mới "${file.name}".`);
                                    });
                                  }
                                  e.target.value = "";
                                }}
                              />
                            </label>
                            {doc.status === "failed" && (
                              <Button
                                variant="outline"
                                size="sm"
                                disabled={busy}
                                onClick={() =>
                                  void runAction(async () => {
                                    await api(`/v1/documents/${doc.id}/retry`, { method: "POST" });
                                    await load(offset);
                                    toast.info(`Đã xếp hàng thử lại xử lý "${doc.title}".`);
                                  })
                                }
                              >
                                <RefreshCw className="h-3.5 w-3.5" /> Thử lại
                              </Button>
                            )}
                            <Button variant="outline" size="sm" onClick={() => openMetaSheet(doc)}>
                              <Tag className="h-3.5 w-3.5" /> Chỉnh sửa
                            </Button>
                            <Button variant="outline" size="sm" onClick={() => openAclSheet(doc)}>
                              <Share2 className="h-3.5 w-3.5" /> Chia sẻ
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-8 w-8 text-danger hover:bg-danger/10"
                              aria-label={`Xóa ${doc.title}`}
                              disabled={busy}
                              onClick={() => setDeleteTarget(doc)}
                            >
                              <Trash2 className="h-4 w-4" />
                            </Button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination footer */}
        {total > PAGE_SIZE && (
          <div className="flex items-center justify-between border-t border-border px-4 py-3 text-xs text-muted-foreground">
            <span>
              Hiển thị {offset + 1}–{Math.min(offset + documents.length, total)} trên {total} tài liệu
            </span>
            <div className="flex items-center gap-1.5">
              <Button
                variant="outline"
                size="sm"
                disabled={offset === 0}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              >
                <ChevronLeft className="h-3.5 w-3.5" /> Trước
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              >
                Sau <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        )}
      </Card>

      {/* Version History Sheet */}
      <Sheet
        open={sheetDoc?.mode === "versions"}
        onClose={() => setSheetDoc(null)}
        title="Lịch sử phiên bản"
        description={sheetDoc?.doc.title}
      >
        {loadingVersions ? (
          <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted-foreground">
            <Spinner /> Đang tải lịch sử phiên bản…
          </div>
        ) : versionsList.length === 0 ? (
          <EmptyState
            icon={<History className="h-5 w-5" />}
            title="Chưa có phiên bản"
            description="Không tìm thấy bản ghi phiên bản cho tài liệu này."
          />
        ) : (
          <div className="space-y-2.5">
            {versionsList.map((version, idx) => (
              <div
                key={version.id}
                className="flex flex-col gap-2 rounded-xl border border-border bg-card p-3.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-foreground">{version.filename}</p>
                    <p className="mt-0.5 font-mono text-xs text-muted-foreground">
                      #{versionsList.length - idx} · {formatMediaType(version.media_type)} · sha256:{version.content_hash}
                    </p>
                  </div>
                  <StatusBadge value={version.status} />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap gap-1.5">
                    {version.is_active && <Badge variant="success">Đang sử dụng</Badge>}
                    {version.is_latest && !version.is_active && <Badge variant="info">Mới nhất</Badge>}
                  </div>
                  {version.url && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        void runAction(() => openSource(version.url!, version.filename, null))
                      }
                    >
                      Mở <ArrowUpRight className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </Sheet>

      {/* Metadata Editor Sheet */}
      <Sheet
        open={sheetDoc?.mode === "meta"}
        onClose={() => setSheetDoc(null)}
        title="Chỉnh sửa thông tin"
        description={sheetDoc?.doc.title}
      >
        {sheetDoc && (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void runAction(async () => {
                await api(
                  `/v1/documents/${sheetDoc.doc.id}/metadata`,
                  json("PATCH", {
                    title: metaDraft.title.trim() || undefined,
                    category: metaDraft.category.trim() || null,
                    tags: splitCsv(metaDraft.tags),
                    effective_date: metaDraft.effective_date || null,
                  }),
                );
                setSheetDoc(null);
                await load(offset);
                toast.success("Đã cập nhật thông tin tài liệu.");
              });
            }}
          >
            <p className="rounded-lg bg-muted/60 p-3 text-xs text-muted-foreground">
              Thay đổi tên hoặc metadata có hiệu lực ngay lập tức cho bộ lọc RAG.
            </p>
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Tên tài liệu</span>
              <Input
                required
                maxLength={255}
                placeholder="ten-tai-lieu.pdf"
                value={metaDraft.title}
                onChange={(e) => setMetaDraft({ ...metaDraft, title: e.target.value })}
              />
            </label>
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Phân loại</span>
              <Select
                value={metaDraft.category}
                onChange={(e) => setMetaDraft({ ...metaDraft, category: e.target.value })}
              >
                <option value="">—</option>
                {DOCUMENT_CATEGORIES.map((category) => (
                  <option key={category} value={category}>
                    {formatDocumentCategory(category)}
                  </option>
                ))}
                {metaDraft.category &&
                  !(DOCUMENT_CATEGORIES as readonly string[]).includes(metaDraft.category) && (
                    <option value={metaDraft.category}>{formatDocumentCategory(metaDraft.category)}</option>
                  )}
              </Select>
            </label>
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Thẻ</span>
              <Input
                placeholder="hr, 2026, active"
                value={metaDraft.tags}
                onChange={(e) => setMetaDraft({ ...metaDraft, tags: e.target.value })}
              />
            </label>
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Ngày hiệu lực</span>
              <Input
                type="date"
                value={metaDraft.effective_date}
                onChange={(e) => setMetaDraft({ ...metaDraft, effective_date: e.target.value })}
              />
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setSheetDoc(null)}>
                Hủy
              </Button>
              <Button type="submit" disabled={busy}>
                {busy && <Spinner />} Lưu
              </Button>
            </div>
          </form>
        )}
      </Sheet>

      {/* ACL Editor Sheet */}
      <Sheet
        open={sheetDoc?.mode === "acl"}
        onClose={() => setSheetDoc(null)}
        title="Phân quyền chia sẻ"
        description={sheetDoc?.doc.title}
      >
        {sheetDoc && (
          <form
            className="space-y-5"
            onSubmit={(e) => {
              e.preventDefault();
              void runAction(async () => {
                await api(
                  `/v1/documents/${sheetDoc.doc.id}/acl`,
                  json("PATCH", {
                    departments: aclDepartments,
                    members: aclMembers,
                  }),
                );
                setSheetDoc(null);
                await load(offset);
                toast.success("Đã cập nhật phân quyền chia sẻ.");
              });
            }}
          >
            <p className="rounded-lg bg-muted/60 p-3 text-xs text-muted-foreground">
              Chọn phòng ban hoặc thành viên trong tổ chức được phép tra cứu tài liệu này.
            </p>

            <div className="space-y-2">
              <span className="block text-sm font-medium">
                Phòng ban được đọc ({aclDepartments.length})
              </span>
              {directory ? (
                <div className="flex flex-wrap gap-1.5">
                  {directory.departments.map((dept) => {
                    const checked = aclDepartments.includes(dept);
                    return (
                      <button
                        type="button"
                        key={dept}
                        onClick={() => setAclDepartments((prev) => toggleItem(prev, dept))}
                        className={cn(
                          "cursor-pointer rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                          checked
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border bg-card text-foreground hover:bg-muted",
                        )}
                      >
                        {dept}
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Spinner className="h-3.5 w-3.5" /> Đang tải danh sách phòng ban…
                </div>
              )}
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium">
                  Thành viên được đọc ({aclMembers.length})
                </span>
                {aclMembers.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setAclMembers([])}
                    className="cursor-pointer text-xs text-muted-foreground hover:text-foreground"
                  >
                    Bỏ chọn
                  </button>
                )}
              </div>
              <Input
                value={memberSearch}
                onChange={(e) => setMemberSearch(e.target.value)}
                placeholder="Tìm theo tên, phòng ban hoặc vai trò…"
                className="h-8 text-xs"
              />
              {directory ? (() => {
                const q = memberSearch.trim().toLowerCase();
                const shareableMembers = directory.members.filter((m) => {
                  if (m.id === currentMemberId || m.id === sheetDoc.doc.owner_id) return false;
                  if (!q) return true;
                  return (
                    (m.display_name || "").toLowerCase().includes(q) ||
                    m.department.toLowerCase().includes(q) ||
                    m.role.toLowerCase().includes(q) ||
                    m.id.toLowerCase().includes(q) ||
                    m.subject.toLowerCase().includes(q)
                  );
                });
                if (shareableMembers.length === 0) {
                  return (
                    <p className="rounded-lg border border-border px-3 py-4 text-center text-xs text-muted-foreground">
                      Không có thành viên nào khác phù hợp.
                    </p>
                  );
                }
                return (
                  <div className="max-h-56 divide-y divide-border overflow-y-auto rounded-lg border border-border">
                    {shareableMembers.map((member) => {
                      const checked = aclMembers.includes(member.id);
                      return (
                        <label
                          key={member.id}
                          className="flex cursor-pointer items-center gap-3 px-3 py-2 text-xs hover:bg-muted/50"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => setAclMembers((prev) => toggleItem(prev, member.id))}
                            className="h-4 w-4 accent-primary"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 font-medium text-foreground">
                              <span className="truncate font-semibold">
                                {member.display_name || member.subject}
                              </span>
                              <Badge variant="secondary">
                                {member.department}
                              </Badge>
                              <Badge variant="outline">
                                {formatRole(member.role)}
                              </Badge>
                            </div>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                );
              })() : (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Spinner className="h-3.5 w-3.5" /> Đang tải danh sách thành viên…
                </div>
              )}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setSheetDoc(null)}>
                Hủy
              </Button>
              <Button type="submit" disabled={busy}>
                {busy && <Spinner />} Lưu
              </Button>
            </div>
          </form>
        )}
      </Sheet>
      {/* Floating Bulk Action Bar (fixed bottom — zero table layout shift) */}
      {selectedIds.length > 0 && (
        <div
          role="region"
          aria-label="Thao tác hàng loạt"
          className="fixed bottom-5 left-1/2 z-40 flex -translate-x-1/2 items-center gap-3 rounded-2xl border border-border bg-card/95 px-4 py-2.5 text-xs shadow-xl backdrop-blur-md"
        >
          <span className="whitespace-nowrap font-medium text-foreground">
            Đã chọn <strong>{selectedIds.length}</strong> tài liệu
          </span>
          <div className="h-4 w-px bg-border" aria-hidden="true" />
          <div className="flex items-center gap-1.5">
            <Button variant="outline" size="sm" disabled={busy} onClick={() => setBulkMetaOpen(true)}>
              <Tag className="h-3.5 w-3.5" /> Chỉnh sửa
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={busy}
              onClick={() => setBulkDeleteOpen(true)}
            >
              <Trash2 className="h-3.5 w-3.5" /> Xóa
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              title="Bỏ chọn"
              aria-label="Bỏ chọn tất cả"
              onClick={() => setSelectedIds([])}
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        </div>
      )}

      {/* Bulk Metadata Sheet */}
      <Sheet
        open={bulkMetaOpen}
        onClose={() => setBulkMetaOpen(false)}
        title={`Chỉnh sửa cho ${selectedIds.length} tài liệu`}
        description="Áp dụng đồng loạt phân loại, thẻ và ngày hiệu lực cho các tài liệu đã chọn."
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void applyBulkMetadata();
          }}
        >
          <p className="rounded-lg bg-muted/60 p-3 text-xs text-muted-foreground">
            Tên tài liệu của từng tệp được giữ nguyên; các trường metadata sẽ cập nhật ngay lập tức mà không cần reindex.
          </p>
          <label className="block space-y-1.5 text-sm font-medium">
            <span>Phân loại</span>
            <Select
              value={bulkMetaDraft.category}
              onChange={(e) => setBulkMetaDraft({ ...bulkMetaDraft, category: e.target.value })}
            >
              <option value="">—</option>
              {DOCUMENT_CATEGORIES.map((category) => (
                <option key={category} value={category}>
                  {formatDocumentCategory(category)}
                </option>
              ))}
            </Select>
          </label>
          <label className="block space-y-1.5 text-sm font-medium">
            <span>Thẻ</span>
            <Input
              placeholder="hr, 2026, active"
              value={bulkMetaDraft.tags}
              onChange={(e) => setBulkMetaDraft({ ...bulkMetaDraft, tags: e.target.value })}
            />
          </label>
          <label className="block space-y-1.5 text-sm font-medium">
            <span>Ngày hiệu lực</span>
            <Input
              type="date"
              value={bulkMetaDraft.effective_date}
              onChange={(e) => setBulkMetaDraft({ ...bulkMetaDraft, effective_date: e.target.value })}
            />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setBulkMetaOpen(false)}>
              Hủy
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Spinner />} Áp dụng
            </Button>
          </div>
        </form>
      </Sheet>

      <ConfirmDialog
        open={bulkDeleteOpen}
        title={`Xóa ${selectedIds.length} tài liệu đã chọn?`}
        description="Toàn bộ các tài liệu đã chọn cùng phiên bản của chúng sẽ bị vô hiệu hóa ngay lập tức và xóa khỏi chỉ mục tìm kiếm."
        confirmLabel={`Xóa ${selectedIds.length} tài liệu`}
        destructive
        busy={busy}
        onCancel={() => setBulkDeleteOpen(false)}
        onConfirm={() => void applyBulkDelete()}
      />

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Xóa tài liệu?"
        description={
          deleteTarget
            ? `Tài liệu "${deleteTarget.title}" và toàn bộ các phiên bản của nó sẽ bị vô hiệu hóa ngay lập tức và xóa khỏi chỉ mục tìm kiếm.`
            : ""
        }
        confirmLabel="Xóa tài liệu"
        destructive
        busy={busy}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (!deleteTarget) return;
          const target = deleteTarget;
          void runAction(async () => {
            await api(`/v1/documents/${target.id}`, { method: "DELETE" });
            setDeleteTarget(null);
            await load(offset);
            toast.success(`Đã xóa "${target.title}".`);
          });
        }}
      />
    </div>
  );
}

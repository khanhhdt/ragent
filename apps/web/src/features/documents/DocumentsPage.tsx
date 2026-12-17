import { useEffect, useRef, useState, type DragEvent } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FolderOpen,
  Tag,
  Trash2,
  Upload,
  X,
  XCircle,
} from "lucide-react";
import { api, apiWithHeaders, json, openSource } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { DocumentRow, DocumentSummary, TenantDirectory } from "@/lib/types";
import { cn, documentExtensions, errorMessage } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";
import { DocumentSheets, type ActiveDocSheet } from "./DocumentSheets";
import { DocumentsTable } from "./DocumentsTable";

const PAGE_SIZE = 25;

const EMPTY_SUMMARY: DocumentSummary = {
  total: 0,
  ready: 0,
  processing: 0,
  queued: 0,
  failed: 0,
};

type UploadQueueItem = {
  id: string;
  name: string;
  status: "pending" | "uploading" | "done" | "error";
  detail?: string;
};

export function DocumentsPage({ currentMemberId }: { currentMemberId?: string }) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [offset, setOffset] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [dragging, setDragging] = useState(false);
  const [uploadQueue, setUploadQueue] = useState<UploadQueueItem[]>([]);
  const clearQueueTimerRef = useRef<number | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [bookmarkedOnly, setBookmarkedOnly] = useState(false);

  const [sheetDoc, setSheetDoc] = useState<ActiveDocSheet>(null);
  const [deleteTarget, setDeleteTarget] = useState<DocumentRow | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [bulkMetaOpen, setBulkMetaOpen] = useState(false);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchTerm.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(timer);
  }, [searchTerm]);

  useEffect(() => {
    return () => {
      if (clearQueueTimerRef.current !== null) {
        window.clearTimeout(clearQueueTimerRef.current);
      }
    };
  }, []);

  const summaryQuery = useQuery({
    queryKey: queryKeys.documentsSummary,
    queryFn: () => api<DocumentSummary>("/v1/documents/summary"),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && (data.queued > 0 || data.processing > 0) ? 3000 : false;
    },
  });

  const summary = summaryQuery.data ?? EMPTY_SUMMARY;
  const hasPendingIngest = summary.queued > 0 || summary.processing > 0;

  const docsQuery = useQuery({
    queryKey: queryKeys.documents({
      offset,
      q: debouncedSearch,
      status: statusFilter,
      bookmarked: bookmarkedOnly,
    }),
    queryFn: async () => {
      const params = new URLSearchParams({
        offset: String(offset),
        limit: String(PAGE_SIZE),
      });
      if (debouncedSearch) params.set("q", debouncedSearch);
      if (statusFilter && statusFilter !== "all") params.set("status", statusFilter);
      if (bookmarkedOnly) params.set("bookmarked", "true");
      const { data, headers } = await apiWithHeaders<DocumentRow[]>(
        `/v1/documents?${params.toString()}`,
      );
      return {
        items: data,
        total: Number(headers.get("X-Total-Count") ?? data.length),
      };
    },
    placeholderData: keepPreviousData,
    refetchInterval: hasPendingIngest ? 3000 : false,
  });

  const directoryQuery = useQuery({
    queryKey: queryKeys.directory,
    queryFn: () => api<TenantDirectory>("/v1/directory"),
    enabled: sheetDoc?.mode === "acl",
    staleTime: 60_000,
  });

  const documents = docsQuery.data?.items ?? [];
  const total = docsQuery.data?.total ?? 0;
  const loading = docsQuery.isLoading;
  const queryError = docsQuery.error ? errorMessage(docsQuery.error) : "";

  async function invalidateDocuments() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.documentsAll }),
      queryClient.invalidateQueries({ queryKey: queryKeys.documentsSummary }),
      queryClient.invalidateQueries({ queryKey: queryKeys.backgroundJobs }),
      queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary }),
    ]);
  }

  async function toggleBookmark(doc: DocumentRow) {
    try {
      await api(`/v1/documents/${doc.id}/bookmark`, {
        method: doc.bookmarked ? "DELETE" : "POST",
      });
      await invalidateDocuments();
      toast.success(
        doc.bookmarked ? `Đã bỏ đánh dấu "${doc.title}".` : `Đã đánh dấu "${doc.title}".`,
      );
    } catch (caught) {
      toast.error(errorMessage(caught));
    }
  }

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
        invalidateDocuments(),
        queryClient.invalidateQueries({ queryKey: queryKeys.directory }),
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
          prev.map((item) =>
            item.id === itemId ? { ...item, status: "error", detail: reason } : item,
          ),
        );
      }
    }

    if (succeeded > 0) {
      setOffset(0);
      await invalidateDocuments();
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

  async function applyBulkMetadata(draft: {
    category: string;
    tags: string[];
    effective_date: string;
  }) {
    if (selectedIds.length === 0) return;
    setBusy(true);
    setError("");
    let ok = 0;
    let failed = 0;
    const payload = {
      category: draft.category.trim() || null,
      tags: draft.tags,
      effective_date: draft.effective_date || null,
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
    setSelectedIds([]);
    await invalidateDocuments();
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
    await invalidateDocuments();
    setBusy(false);
    if (failed === 0) {
      toast.success(`Đã xóa ${ok} tài liệu.`);
    } else {
      toast.info(`Đã xóa ${ok} tài liệu (${failed} tài liệu không thể xóa).`);
    }
  }

  const hasActiveSearch = Boolean(debouncedSearch || statusFilter !== "all");
  const showFullUploadCard = summary.total === 0 || uploadQueue.length > 0;

  return (
    <div
      className="relative space-y-5"
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          setDragging(false);
        }
      }}
      onDrop={handleDrop}
    >
      {/* Full-page drag & drop overlay */}
      {dragging && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-background/80 backdrop-blur-sm"
        >
          <div className="flex flex-col items-center gap-3 rounded-2xl border-2 border-dashed border-primary bg-card/95 px-10 py-8 text-center shadow-pop">
            <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary-soft text-primary">
              <Upload className="h-6 w-6" />
            </span>
            <p className="text-base font-semibold text-foreground">
              Thả tệp để tải lên thư viện tài liệu
            </p>
            <p className="text-xs text-muted-foreground">
              Hỗ trợ PDF, DOCX, XLSX, PPTX, TXT, MD, HTML (tối đa 20 MB/tệp)
            </p>
          </div>
        </div>
      )}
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
            <p className="mt-1 text-2xl font-semibold tracking-tight text-foreground">
              {summary.total}
            </p>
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
            <p className="mt-1 text-2xl font-semibold tracking-tight text-success">
              {summary.ready}
            </p>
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
            <p className="mt-1 text-2xl font-semibold tracking-tight text-danger">
              {summary.failed}
            </p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-danger/12 text-danger">
            <AlertTriangle className="h-5 w-5" />
          </span>
        </button>
      </div>

      {/* Full dropzone card (shown when library is empty or uploading) */}
      {showFullUploadCard && (
        <Card className="transition-colors">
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

        {uploadQueue.length > 0 &&
          (() => {
            const completed = uploadQueue.filter(
              (item) => item.status === "done" || item.status === "error",
            ).length;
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
                        {item.status === "uploading" && (
                          <Spinner className="h-3.5 w-3.5 shrink-0 text-primary" />
                        )}
                        {item.status === "done" && (
                          <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-success" />
                        )}
                        {item.status === "error" && (
                          <XCircle className="h-3.5 w-3.5 shrink-0 text-danger" />
                        )}
                        {item.status === "pending" && (
                          <span className="h-3.5 w-3.5 shrink-0 rounded-full border border-border" />
                        )}
                        <span className="truncate font-medium">{item.name}</span>
                      </span>
                      {item.detail && <span className="truncate text-danger">{item.detail}</span>}
                    </div>
                  ))}
                </div>
              </div>
            );
          })()}
        </Card>
      )}

      <ErrorAlert error={error || queryError} />

      <DocumentsTable
        documents={documents}
        total={total}
        pageSize={PAGE_SIZE}
        offset={offset}
        loading={loading}
        refreshing={refreshing}
        hasPendingIngest={hasPendingIngest}
        busy={busy}
        searchTerm={searchTerm}
        statusFilter={statusFilter}
        bookmarkedOnly={bookmarkedOnly}
        bookmarkedCount={summary.bookmarked ?? 0}
        hasActiveSearch={hasActiveSearch || bookmarkedOnly}
        selectedIds={selectedIds}
        showToolbarUpload={!showFullUploadCard}
        onUploadFiles={(files) => void uploadBatch(files)}
        onSearchChange={setSearchTerm}
        onStatusFilterChange={(val) => {
          setStatusFilter(val);
          setOffset(0);
        }}
        onToggleBookmarkedOnly={() => {
          setBookmarkedOnly((prev) => !prev);
          setOffset(0);
        }}
        onToggleBookmark={(doc) => void toggleBookmark(doc)}
        onRefresh={() => void handleRefresh()}
        onOffsetChange={setOffset}
        onSelectedIdsChange={setSelectedIds}
        onOpenDocument={(doc) => {
          if (!doc.active_version_id) return;
          void runAction(() =>
            openSource(
              `/v1/documents/${doc.id}/versions/${doc.active_version_id}/content`,
              doc.title,
              null,
            ),
          );
        }}
        onOpenVersions={(doc) => setSheetDoc({ doc, mode: "versions" })}
        onOpenMeta={(doc) => setSheetDoc({ doc, mode: "meta" })}
        onOpenAcl={(doc) => setSheetDoc({ doc, mode: "acl" })}
        onUploadVersion={(doc, file) => {
          void runAction(async () => {
            await uploadSingle(file, `/v1/documents/${doc.id}/versions`);
            setOffset(0);
            await invalidateDocuments();
            toast.success(`Đã cập nhật phiên bản mới "${file.name}".`);
          });
        }}
        onRetry={(doc) => {
          void runAction(async () => {
            await api(`/v1/documents/${doc.id}/retry`, { method: "POST" });
            await invalidateDocuments();
            toast.info(`Đã xếp hàng thử lại xử lý "${doc.title}".`);
          });
        }}
        onRequestDelete={setDeleteTarget}
      />

      <DocumentSheets
        sheetDoc={sheetDoc}
        onClose={() => setSheetDoc(null)}
        onTabChange={(nextTab) =>
          setSheetDoc((prev) => (prev ? { ...prev, mode: nextTab } : null))
        }
        currentMemberId={currentMemberId}
        directory={directoryQuery.data ?? null}
        busy={busy}
        onRunAction={runAction}
        onOpenVersionUrl={(url, filename) => {
          void runAction(() => openSource(url, filename, null));
        }}
        onSaved={async (message) => {
          await invalidateDocuments();
          toast.success(message);
        }}
        bulkMetaOpen={bulkMetaOpen}
        selectedCount={selectedIds.length}
        onCloseBulkMeta={() => setBulkMetaOpen(false)}
        onApplyBulkMetadata={applyBulkMetadata}
      />

      {/* Floating Bulk Action Bar */}
      {selectedIds.length > 0 && (
        <div
          role="region"
          aria-label="Thao tác hàng loạt"
          className="fixed bottom-5 left-1/2 z-40 flex -translate-x-1/2 items-center gap-3 rounded-2xl border border-border bg-card/95 px-4 py-2.5 text-xs shadow-pop backdrop-blur-md"
        >
          <span className="whitespace-nowrap font-medium text-foreground">
            Đã chọn <strong>{selectedIds.length}</strong> tài liệu
          </span>
          <div className="h-4 w-px bg-border" aria-hidden="true" />
          <div className="flex items-center gap-1.5">
            <Button
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => setBulkMetaOpen(true)}
            >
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
            await invalidateDocuments();
            toast.success(`Đã xóa "${target.title}".`);
          });
        }}
      />
    </div>
  );
}

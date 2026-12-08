import { useCallback, useEffect, useMemo, useState, type DragEvent } from "react";
import {
  ArrowUpRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FileText,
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
import type { DocumentRow, TenantDirectory } from "@/lib/types";
import { cn, documentExtensions, errorMessage, formatMediaType, splitCsv, toggleItem } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { Sheet } from "@/components/ui/sheet";
import { useToast } from "@/components/ui/toast";

const PAGE_SIZE = 25;

type UploadQueueItem = {
  id: string;
  name: string;
  status: "pending" | "uploading" | "done" | "error";
  detail?: string;
};

export function DocumentsPage() {
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [dragging, setDragging] = useState(false);
  const [uploadMeta, setUploadMeta] = useState({ category: "", tags: "", effective_date: "" });
  const [uploadQueue, setUploadQueue] = useState<UploadQueueItem[]>([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");

  const [sheetDoc, setSheetDoc] = useState<{ doc: DocumentRow; mode: "meta" | "acl" } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DocumentRow | null>(null);
  const [metaDraft, setMetaDraft] = useState({ category: "", tags: "", effective_date: "" });
  const [aclDepartments, setAclDepartments] = useState<string[]>([]);
  const [aclMembers, setAclMembers] = useState<string[]>([]);
  const [directory, setDirectory] = useState<TenantDirectory | null>(null);
  const [memberSearch, setMemberSearch] = useState("");
  const toast = useToast();

  const load = useCallback(async (pageOffset = offset) => {
    const { data, headers } = await apiWithHeaders<DocumentRow[]>(
      `/v1/documents?offset=${pageOffset}&limit=${PAGE_SIZE}`,
    );
    setDocuments(data);
    setTotal(Number(headers.get("X-Total-Count") || data.length));
    setLoading(false);
  }, [offset]);

  const hasPendingIngest = useMemo(
    () => documents.some((doc) => doc.status === "queued" || doc.status === "processing"),
    [documents],
  );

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

  async function uploadSingle(file: File, path: string, includeMeta = false) {
    const body = new FormData();
    body.set("file", file);
    if (includeMeta) {
      if (uploadMeta.category.trim()) body.set("category", uploadMeta.category.trim());
      if (uploadMeta.tags.trim()) body.set("tags", uploadMeta.tags.trim());
      if (uploadMeta.effective_date) body.set("effective_date", uploadMeta.effective_date);
    }
    await api(path, { method: "POST", body });
  }

  async function uploadBatch(files: File[]) {
    if (files.length === 0) return;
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
        await uploadSingle(file, "/v1/documents", true);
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
      setUploadMeta({ category: "", tags: "", effective_date: "" });
      await load(offset).catch(() => undefined);
      toast.success(
        succeeded === files.length
          ? `Đã tải lên ${succeeded} tài liệu và đưa vào hàng đợi lập chỉ mục.`
          : `Đã tải lên ${succeeded}/${files.length} tài liệu.`,
      );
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
      category: doc.category || "",
      tags: doc.tags?.join(", ") || "",
      effective_date: doc.effective_date || "",
    });
    setSheetDoc({ doc, mode: "meta" });
  }

  function openAclSheet(doc: DocumentRow) {
    setAclDepartments(doc.acl?.departments || []);
    setAclMembers(doc.acl?.members || []);
    setMemberSearch("");
    setSheetDoc({ doc, mode: "acl" });
    if (!directory) {
      void api<TenantDirectory>("/v1/directory")
        .then(setDirectory)
        .catch(() => undefined);
    }
  }

  const filteredDocs = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    return documents.filter((doc) => {
      if (statusFilter !== "all" && doc.status !== statusFilter) return false;
      if (!q) return true;
      return (
        doc.title.toLowerCase().includes(q) ||
        (doc.category || "").toLowerCase().includes(q) ||
        (doc.source_id || "").toLowerCase().includes(q) ||
        (doc.tags || []).some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [documents, searchTerm, statusFilter]);

  const counts = useMemo(() => {
    let ready = 0;
    let processing = 0;
    let failed = 0;
    for (const doc of documents) {
      if (doc.status === "ready") ready += 1;
      else if (doc.status === "processing" || doc.status === "queued") processing += 1;
      else if (doc.status === "failed") failed += 1;
    }
    return { ready, processing, failed };
  }, [documents]);

  return (
    <div className="space-y-5">
      {/* KPI strip */}
      <div className="grid gap-3 sm:grid-cols-4">
        <Card className="p-4">
          <p className="text-xs font-medium text-muted-foreground">Tổng tài liệu</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight">{total}</p>
        </Card>
        <Card className="p-4">
          <p className="text-xs font-medium text-muted-foreground">Sẵn sàng tra cứu</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight text-emerald-600 dark:text-emerald-400">
            {counts.ready}
          </p>
        </Card>
        <Card className="p-4">
          <p className="text-xs font-medium text-muted-foreground">Đang xử lý / chờ</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight text-sky-600 dark:text-sky-400">
            {counts.processing}
          </p>
        </Card>
        <Card className="p-4">
          <p className="text-xs font-medium text-muted-foreground">Cần xử lý lỗi</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight text-red-600 dark:text-red-400">
            {counts.failed}
          </p>
        </Card>
      </div>

      {/* Drag & drop upload + optional business metadata */}
      <Card
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
        className={cn(
          "transition-colors",
          dragging && "border-primary bg-accent/40 ring-2 ring-primary/25",
        )}
      >
        <div className="flex flex-col justify-between gap-4 p-5 sm:flex-row sm:items-center">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent text-accent-foreground">
              <Upload className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold">Tải lên tài liệu mới</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Kéo thả một hoặc nhiều tệp vào đây · Hỗ trợ PDF, DOCX, XLSX, PPTX, TXT, MD, HTML (tối đa 20 MB/tệp)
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
            Chọn tệp tải lên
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

        <div className="grid gap-3 border-t border-border bg-muted/30 px-5 py-3.5 sm:grid-cols-3">
          <label className="space-y-1 text-xs font-medium text-muted-foreground">
            <span>Phân loại (tùy chọn)</span>
            <Input
              placeholder="policy, contract, runbook"
              value={uploadMeta.category}
              onChange={(e) => setUploadMeta({ ...uploadMeta, category: e.target.value })}
              className="h-8 bg-card text-xs"
            />
          </label>
          <label className="space-y-1 text-xs font-medium text-muted-foreground">
            <span>Thẻ (phân tách bằng dấu phẩy)</span>
            <Input
              placeholder="hr, 2026, nội bộ"
              value={uploadMeta.tags}
              onChange={(e) => setUploadMeta({ ...uploadMeta, tags: e.target.value })}
              className="h-8 bg-card text-xs"
            />
          </label>
          <label className="space-y-1 text-xs font-medium text-muted-foreground">
            <span>Ngày hiệu lực</span>
            <Input
              type="date"
              value={uploadMeta.effective_date}
              onChange={(e) => setUploadMeta({ ...uploadMeta, effective_date: e.target.value })}
              className="h-8 bg-card text-xs"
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
                      {item.status === "done" && <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />}
                      {item.status === "error" && <XCircle className="h-3.5 w-3.5 shrink-0 text-red-600 dark:text-red-400" />}
                      {item.status === "pending" && <span className="h-3.5 w-3.5 shrink-0 rounded-full border border-border" />}
                      <span className="truncate font-medium">{item.name}</span>
                    </span>
                    {item.detail && (
                      <span className="truncate text-red-600 dark:text-red-400">{item.detail}</span>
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
              onChange={(e) => setStatusFilter(e.target.value)}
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
              onClick={() => void load(offset).catch((e) => setError(errorMessage(e)))}
              title="Làm mới danh sách"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", hasPendingIngest && "animate-spin")} />
              <span className="hidden sm:inline">Làm mới</span>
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
              title={documents.length === 0 ? "Chưa có tài liệu nào" : "Không có tài liệu khớp bộ lọc"}
              description={
                documents.length === 0
                  ? "Tải lên tài liệu đầu tiên để lập chỉ mục tìm kiếm hybrid (dense vector + BM25)."
                  : "Thử xóa từ khóa tìm kiếm hoặc chọn trạng thái khác."
              }
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-border bg-muted/40 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th className="px-4 py-3">Tài liệu</th>
                  <th className="px-4 py-3">Trạng thái</th>
                  <th className="px-4 py-3">Metadata nghiệp vụ</th>
                  <th className="px-4 py-3 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {filteredDocs.map((doc) => (
                  <tr key={doc.id} className="transition-colors hover:bg-muted/30">
                    <td className="px-4 py-3.5 align-top">
                      <div className="flex items-start gap-2.5">
                        <FileText className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                        <div className="min-w-0">
                          <div className="font-medium text-foreground break-words">{doc.title}</div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                            <Badge variant="outline" className="text-[11px]">
                              {formatMediaType(doc.media_type)}
                            </Badge>
                            {doc.source_id && (
                              <Badge variant="info" className="text-[11px]">
                                nguồn: {doc.source_id}
                              </Badge>
                            )}
                          </div>
                          {doc.error && (
                            <p className="mt-1.5 text-xs text-red-600 dark:text-red-400">{doc.error}</p>
                          )}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <StatusBadge value={doc.status} />
                    </td>
                    <td className="px-4 py-3.5 align-top">
                      <div className="flex flex-wrap gap-1.5">
                        {doc.category && <Badge variant="default">{doc.category}</Badge>}
                        {doc.effective_date && <Badge variant="outline">{doc.effective_date}</Badge>}
                        {doc.tags?.map((tag) => (
                          <Badge key={tag} variant="secondary">
                            #{tag}
                          </Badge>
                        ))}
                        {!doc.category && !doc.effective_date && (!doc.tags || doc.tags.length === 0) && (
                          <span className="text-xs text-muted-foreground/70">—</span>
                        )}
                      </div>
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
                        {doc.can_manage && (
                          <>
                            <label
                              className={cn(
                                "inline-flex h-8 cursor-pointer items-center justify-center rounded-lg border border-border bg-card px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted/70",
                                busy && "pointer-events-none opacity-50",
                              )}
                            >
                              Bản mới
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
                                      await load(offset);
                                      toast.success(`Đã tải phiên bản mới cho "${doc.title}".`);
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
                              <Tag className="h-3.5 w-3.5" /> Metadata
                            </Button>
                            <Button variant="outline" size="sm" onClick={() => openAclSheet(doc)}>
                              <Share2 className="h-3.5 w-3.5" /> Chia sẻ
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-8 w-8 text-red-600 hover:bg-red-500/10 hover:text-red-700 dark:text-red-400"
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

      {/* Metadata Editor Sheet */}
      <Sheet
        open={sheetDoc?.mode === "meta"}
        onClose={() => setSheetDoc(null)}
        title="Chỉnh sửa Metadata"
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
                    category: metaDraft.category.trim() || null,
                    tags: splitCsv(metaDraft.tags),
                    effective_date: metaDraft.effective_date || null,
                  }),
                );
                setSheetDoc(null);
                await load(offset);
                toast.success("Đã cập nhật metadata tài liệu.");
              });
            }}
          >
            <p className="rounded-lg bg-muted/60 p-3 text-xs text-muted-foreground">
              Thay đổi metadata có hiệu lực ngay lập tức cho bộ lọc RAG (pre-filter trên PostgreSQL) mà không cần reindex Qdrant.
            </p>
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Phân loại</span>
              <Input
                placeholder="policy, contract, runbook"
                value={metaDraft.category}
                onChange={(e) => setMetaDraft({ ...metaDraft, category: e.target.value })}
              />
            </label>
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Thẻ (phân tách bằng dấu phẩy)</span>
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
                {busy && <Spinner />} Lưu metadata
              </Button>
            </div>
          </form>
        )}
      </Sheet>

      {/* ACL Editor Sheet */}
      <Sheet
        open={sheetDoc?.mode === "acl"}
        onClose={() => setSheetDoc(null)}
        title="Phân quyền chia sẻ (ACL)"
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
              Chọn phòng ban hoặc thành viên trong tổ chức được phép tra cứu tài liệu này (chủ sở hữu và admin luôn có quyền đọc).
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
                    Bỏ chọn hết
                  </button>
                )}
              </div>
              <Input
                value={memberSearch}
                onChange={(e) => setMemberSearch(e.target.value)}
                placeholder="Lọc theo phòng ban, vai trò hoặc ID…"
                className="h-8 text-xs"
              />
              {directory ? (
                <div className="max-h-56 divide-y divide-border overflow-y-auto rounded-lg border border-border">
                  {directory.members
                    .filter((m) => {
                      const q = memberSearch.trim().toLowerCase();
                      if (!q) return true;
                      return (
                        m.department.toLowerCase().includes(q) ||
                        m.role.toLowerCase().includes(q) ||
                        m.id.toLowerCase().includes(q) ||
                        m.subject.toLowerCase().includes(q)
                      );
                    })
                    .map((member) => {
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
                            <div className="flex items-center gap-1.5 font-medium text-foreground">
                              <span>{member.department}</span>
                              <span className="text-muted-foreground">·</span>
                              <Badge variant="outline" className="text-[10px]">
                                {member.role}
                              </Badge>
                            </div>
                            <p className="truncate font-mono text-[11px] text-muted-foreground">
                              {member.id}
                            </p>
                          </div>
                        </label>
                      );
                    })}
                </div>
              ) : (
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
                {busy && <Spinner />} Lưu phân quyền
              </Button>
            </div>
          </form>
        )}
      </Sheet>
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

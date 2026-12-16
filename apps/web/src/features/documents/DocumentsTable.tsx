import { useRef, useState } from "react";
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  FileText,
  History,
  MoreHorizontal,
  RefreshCw,
  Search,
  Share2,
  Tag,
  Trash2,
  Upload,
} from "lucide-react";
import type { DocumentRow } from "@/lib/types";
import {
  cn,
  documentExtensions,
  formatDocumentCategory,
  formatMediaType,
  toggleItem,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { TableSkeleton } from "@/components/ui/skeleton";

export function DocumentsTable({
  documents,
  total,
  pageSize,
  offset,
  loading,
  refreshing,
  hasPendingIngest,
  busy,
  searchTerm,
  statusFilter,
  hasActiveSearch,
  selectedIds,
  onSearchChange,
  onStatusFilterChange,
  onRefresh,
  onOffsetChange,
  onSelectedIdsChange,
  onOpenDocument,
  onOpenVersions,
  onOpenMeta,
  onOpenAcl,
  onUploadVersion,
  onRetry,
  onRequestDelete,
}: {
  documents: DocumentRow[];
  total: number;
  pageSize: number;
  offset: number;
  loading: boolean;
  refreshing: boolean;
  hasPendingIngest: boolean;
  busy: boolean;
  searchTerm: string;
  statusFilter: string;
  hasActiveSearch: boolean;
  selectedIds: string[];
  onSearchChange: (value: string) => void;
  onStatusFilterChange: (value: string) => void;
  onRefresh: () => void;
  onOffsetChange: (nextOffset: number) => void;
  onSelectedIdsChange: (updater: (prev: string[]) => string[]) => void;
  onOpenDocument: (doc: DocumentRow) => void;
  onOpenVersions: (doc: DocumentRow) => void;
  onOpenMeta: (doc: DocumentRow) => void;
  onOpenAcl: (doc: DocumentRow) => void;
  onUploadVersion: (doc: DocumentRow, file: File) => void;
  onRetry: (doc: DocumentRow) => void;
  onRequestDelete: (doc: DocumentRow) => void;
}) {
  const versionInputRef = useRef<HTMLInputElement | null>(null);
  const [versionUploadDoc, setVersionUploadDoc] = useState<DocumentRow | null>(null);

  const manageableIdsOnPage = documents.filter((doc) => doc.can_manage).map((doc) => doc.id);
  const allPageSelected =
    manageableIdsOnPage.length > 0 && manageableIdsOnPage.every((id) => selectedIds.includes(id));

  function toggleSelectAllPage() {
    if (allPageSelected) {
      onSelectedIdsChange((prev) => prev.filter((id) => !manageableIdsOnPage.includes(id)));
    } else {
      onSelectedIdsChange((prev) => Array.from(new Set([...prev, ...manageableIdsOnPage])));
    }
  }

  function triggerVersionUpload(doc: DocumentRow) {
    setVersionUploadDoc(doc);
    setTimeout(() => versionInputRef.current?.click(), 0);
  }

  return (
    <Card className="overflow-hidden">
      {/* Shared hidden file input for version upload triggered from DropdownMenu */}
      <input
        ref={versionInputRef}
        type="file"
        className="sr-only"
        accept={documentExtensions}
        disabled={busy}
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file && versionUploadDoc) {
            onUploadVersion(versionUploadDoc, file);
          }
          e.target.value = "";
          setVersionUploadDoc(null);
        }}
      />

      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div className="relative min-w-[220px] flex-1 max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input
            value={searchTerm}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Tìm theo tiêu đề, phân loại, thẻ…"
            className="pl-9"
          />
        </div>
        <div className="flex items-center gap-2">
          <Select
            aria-label="Lọc trạng thái"
            value={statusFilter}
            onChange={(e) => onStatusFilterChange(e.target.value)}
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
            onClick={onRefresh}
            title="Làm mới danh sách"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", (refreshing || hasPendingIngest) && "animate-spin")}
            />
            <span className="hidden sm:inline">{refreshing ? "Đang tải…" : "Làm mới"}</span>
          </Button>
        </div>
      </div>

      {loading ? (
        <TableSkeleton rows={6} />
      ) : documents.length === 0 ? (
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
              {documents.map((doc) => {
                const tags = doc.tags || [];
                const visibleTags = tags.slice(0, 3);
                const hiddenTagCount = tags.length - visibleTags.length;

                return (
                  <tr
                    key={doc.id}
                    className={cn(
                      "group transition-colors hover:bg-muted/35",
                      selectedIds.includes(doc.id) && "bg-primary-soft/40",
                    )}
                  >
                    <td className="w-10 px-4 py-3.5 align-top">
                      {doc.can_manage && (
                        <input
                          type="checkbox"
                          aria-label={`Chọn ${doc.title}`}
                          checked={selectedIds.includes(doc.id)}
                          onChange={() => onSelectedIdsChange((prev) => toggleItem(prev, doc.id))}
                          className="mt-0.5 h-4 w-4 accent-primary"
                        />
                      )}
                    </td>
                    <td className="px-4 py-3.5 align-top">
                      <div className="flex items-start gap-2.5">
                        <FileText className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                        <div className="min-w-0">
                          <div className="font-medium text-foreground break-words">{doc.title}</div>
                          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                            <Badge variant="outline">{formatMediaType(doc.media_type)}</Badge>
                            {doc.source_id && <Badge variant="info">nguồn: {doc.source_id}</Badge>}
                            {doc.category && (
                              <Badge variant="default">
                                {formatDocumentCategory(doc.category)}
                              </Badge>
                            )}
                            {doc.effective_date && (
                              <Badge variant="outline">{doc.effective_date}</Badge>
                            )}
                            {visibleTags.map((tag) => (
                              <Badge key={tag} variant="secondary">
                                #{tag}
                              </Badge>
                            ))}
                            {hiddenTagCount > 0 && (
                              <Badge variant="secondary" title={tags.slice(3).map((t) => `#${t}`).join(", ")}>
                                +{hiddenTagCount}
                              </Badge>
                            )}
                          </div>
                          {doc.error && <p className="mt-1.5 text-xs text-danger">{doc.error}</p>}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <StatusBadge value={doc.status} />
                    </td>
                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <div className="flex items-center justify-end gap-1">
                        {doc.status === "failed" && doc.can_manage && (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={busy}
                            onClick={() => onRetry(doc)}
                          >
                            <RefreshCw className="h-3.5 w-3.5" /> Thử lại
                          </Button>
                        )}
                        {doc.active_version_id && (
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => onOpenDocument(doc)}
                          >
                            Mở <ArrowUpRight className="h-3.5 w-3.5" />
                          </Button>
                        )}

                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-8 w-8 text-muted-foreground hover:text-foreground"
                              aria-label={`Thao tác cho ${doc.title}`}
                            >
                              <MoreHorizontal className="h-4 w-4" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem onSelect={() => onOpenVersions(doc)}>
                              <History className="h-3.5 w-3.5 text-muted-foreground" />
                              Lịch sử phiên bản
                            </DropdownMenuItem>
                            {doc.can_manage && (
                              <>
                                <DropdownMenuItem
                                  disabled={busy}
                                  onSelect={() => triggerVersionUpload(doc)}
                                >
                                  <Upload className="h-3.5 w-3.5 text-muted-foreground" />
                                  Cập nhật phiên bản mới
                                </DropdownMenuItem>
                                <DropdownMenuItem onSelect={() => onOpenMeta(doc)}>
                                  <Tag className="h-3.5 w-3.5 text-muted-foreground" />
                                  Chỉnh sửa thông tin
                                </DropdownMenuItem>
                                <DropdownMenuItem onSelect={() => onOpenAcl(doc)}>
                                  <Share2 className="h-3.5 w-3.5 text-muted-foreground" />
                                  Phân quyền chia sẻ
                                </DropdownMenuItem>
                                <DropdownMenuSeparator />
                                <DropdownMenuItem
                                  variant="destructive"
                                  disabled={busy}
                                  onSelect={() => onRequestDelete(doc)}
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                  Xóa tài liệu
                                </DropdownMenuItem>
                              </>
                            )}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Pagination footer */}
      {total > pageSize && (
        <div className="flex items-center justify-between border-t border-border px-4 py-3 text-xs text-muted-foreground">
          <span>
            Hiển thị {offset + 1}–{Math.min(offset + documents.length, total)} trên {total} tài liệu
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              variant="outline"
              size="sm"
              disabled={offset === 0}
              onClick={() => onOffsetChange(Math.max(0, offset - pageSize))}
            >
              <ChevronLeft className="h-3.5 w-3.5" /> Trước
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={offset + pageSize >= total}
              onClick={() => onOffsetChange(offset + pageSize)}
            >
              Sau <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}

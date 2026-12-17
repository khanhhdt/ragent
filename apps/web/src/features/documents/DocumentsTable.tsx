import { useRef, useState } from "react";
import {
  ArrowUpRight,
  Bookmark,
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
import { EmptyState, Spinner } from "@/components/ui/empty";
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
  bookmarkedOnly = false,
  bookmarkedCount = 0,
  hasActiveSearch,
  selectedIds,
  showToolbarUpload = false,
  onUploadFiles,
  onSearchChange,
  onStatusFilterChange,
  onToggleBookmarkedOnly,
  onToggleBookmark,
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
  bookmarkedOnly?: boolean;
  bookmarkedCount?: number;
  hasActiveSearch: boolean;
  selectedIds: string[];
  showToolbarUpload?: boolean;
  onUploadFiles?: (files: File[]) => void;
  onSearchChange: (value: string) => void;
  onStatusFilterChange: (value: string) => void;
  onToggleBookmarkedOnly?: () => void;
  onToggleBookmark?: (doc: DocumentRow) => void;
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

  function renderActionMenu(doc: DocumentRow) {
    return (
      <div className="flex items-center justify-end gap-1">
        {onToggleBookmark && (
          <Button
            variant="ghost"
            size="icon"
            className={cn(
              "h-8 w-8",
              doc.bookmarked
                ? "text-warning hover:text-warning"
                : "text-muted-foreground hover:text-foreground",
            )}
            aria-label={doc.bookmarked ? `Bỏ đánh dấu ${doc.title}` : `Đánh dấu ${doc.title}`}
            title={doc.bookmarked ? "Bỏ đánh dấu tài liệu" : "Đánh dấu tài liệu hay dùng"}
            onClick={() => onToggleBookmark(doc)}
          >
            <Bookmark className={cn("h-4 w-4", doc.bookmarked && "fill-current")} />
          </Button>
        )}
        {doc.status === "failed" && doc.can_manage && (
          <Button variant="outline" size="sm" disabled={busy} onClick={() => onRetry(doc)}>
            <RefreshCw className="h-3.5 w-3.5" /> Thử lại
          </Button>
        )}
        {doc.active_version_id && (
          <Button variant="ghost" size="sm" onClick={() => onOpenDocument(doc)}>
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
            <DropdownMenuItem onSelect={() => onOpenMeta(doc)}>
              <Tag className="h-3.5 w-3.5 text-muted-foreground" />
              {doc.can_manage ? "Chỉnh sửa thông tin" : "Xem chi tiết"}
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onOpenVersions(doc)}>
              <History className="h-3.5 w-3.5 text-muted-foreground" />
              Lịch sử phiên bản
            </DropdownMenuItem>
            {doc.can_manage && (
              <>
                <DropdownMenuItem disabled={busy} onSelect={() => triggerVersionUpload(doc)}>
                  <Upload className="h-3.5 w-3.5 text-muted-foreground" />
                  Cập nhật phiên bản mới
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
    );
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
        <div className="relative min-w-[200px] flex-1 max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input
            value={searchTerm}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Tìm theo tiêu đề, phân loại, thẻ…"
            className="pl-9"
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onToggleBookmarkedOnly && (
            <Button
              variant={bookmarkedOnly ? "default" : "outline"}
              size="sm"
              className="gap-1.5"
              onClick={onToggleBookmarkedOnly}
              aria-pressed={bookmarkedOnly}
            >
              <Bookmark className={cn("h-3.5 w-3.5", bookmarkedOnly && "fill-current")} />
              <span>Đã đánh dấu</span>
              {bookmarkedCount > 0 && (
                <span
                  className={cn(
                    "rounded-full px-1.5 text-[11px] font-semibold",
                    bookmarkedOnly
                      ? "bg-primary-foreground/20 text-primary-foreground"
                      : "bg-muted text-muted-foreground",
                  )}
                >
                  {bookmarkedCount}
                </span>
              )}
            </Button>
          )}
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
          {showToolbarUpload && onUploadFiles && (
            <label
              className={cn(
                "inline-flex h-8 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-primary px-3 text-xs font-medium text-primary-foreground shadow-xs transition-opacity hover:opacity-92",
                busy && "pointer-events-none opacity-50",
              )}
            >
              {busy ? <Spinner className="h-3.5 w-3.5" /> : <Upload className="h-3.5 w-3.5" />}
              Tải lên
              <input
                type="file"
                multiple
                className="sr-only"
                accept={documentExtensions}
                disabled={busy}
                onChange={(e) => {
                  const files = Array.from(e.target.files || []);
                  if (files.length > 0) onUploadFiles(files);
                  e.target.value = "";
                }}
              />
            </label>
          )}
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
                ? "Kéo thả tệp vào bất kỳ đâu trên trang hoặc bấm Tải lên để lập chỉ mục tìm kiếm hybrid."
                : "Thử xóa từ khóa tìm kiếm hoặc chọn trạng thái khác."
            }
          />
        </div>
      ) : (
        <>
          {/* Mobile stacked card view */}
          <div className="divide-y divide-border md:hidden">
            {documents.map((doc) => {
              const tags = doc.tags || [];
              return (
                <div
                  key={doc.id}
                  className={cn(
                    "space-y-2.5 p-4",
                    selectedIds.includes(doc.id) && "bg-primary-soft/40",
                  )}
                >
                  <div className="flex items-start gap-2.5">
                    {doc.can_manage && (
                      <input
                        type="checkbox"
                        aria-label={`Chọn ${doc.title}`}
                        checked={selectedIds.includes(doc.id)}
                        onChange={() => onSelectedIdsChange((prev) => toggleItem(prev, doc.id))}
                        className="mt-1 h-4 w-4 accent-primary"
                      />
                    )}
                    <div className="min-w-0 flex-1">
                      <button
                        type="button"
                        onClick={() => onOpenMeta(doc)}
                        className="cursor-pointer text-left text-sm font-medium text-foreground hover:text-primary break-words"
                      >
                        {doc.title}
                      </button>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        <StatusBadge value={doc.status} />
                        <Badge variant="outline">{formatMediaType(doc.media_type)}</Badge>
                        {doc.category && (
                          <Badge variant="default">{formatDocumentCategory(doc.category)}</Badge>
                        )}
                        {tags.slice(0, 2).map((tag) => (
                          <Badge key={tag} variant="secondary">
                            #{tag}
                          </Badge>
                        ))}
                      </div>
                      {doc.error && <p className="mt-1.5 text-xs text-danger">{doc.error}</p>}
                    </div>
                  </div>
                  <div className="flex justify-end border-t border-border/60 pt-2">
                    {renderActionMenu(doc)}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Desktop table view */}
          <div className="hidden overflow-x-auto md:block">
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
                            onChange={() =>
                              onSelectedIdsChange((prev) => toggleItem(prev, doc.id))
                            }
                            className="mt-0.5 h-4 w-4 accent-primary"
                          />
                        )}
                      </td>
                      <td className="px-4 py-3.5 align-top">
                        <div className="flex items-start gap-2.5">
                          <FileText className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                          <div className="min-w-0">
                            <button
                              type="button"
                              onClick={() => onOpenMeta(doc)}
                              className="cursor-pointer text-left font-medium text-foreground transition-colors hover:text-primary break-words"
                            >
                              {doc.title}
                            </button>
                            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                              <Badge variant="outline">{formatMediaType(doc.media_type)}</Badge>
                              {doc.source_id && (
                                <Badge variant="info">nguồn: {doc.source_id}</Badge>
                              )}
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
                                <Badge
                                  variant="secondary"
                                  title={tags
                                    .slice(3)
                                    .map((t) => `#${t}`)
                                    .join(", ")}
                                >
                                  +{hiddenTagCount}
                                </Badge>
                              )}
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
                      <td className="px-4 py-3.5 align-top whitespace-nowrap">
                        {renderActionMenu(doc)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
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

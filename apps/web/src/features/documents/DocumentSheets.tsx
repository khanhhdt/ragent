import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, History } from "lucide-react";
import { api, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { DocumentRow, DocumentVersionRow, TenantDirectory } from "@/lib/types";
import {
  cn,
  formatDocumentCategory,
  formatMediaType,
  formatRole,
  splitCsv,
  toggleItem,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { Sheet } from "@/components/ui/sheet";
import { CardListSkeleton } from "@/components/ui/skeleton";

const DOCUMENT_CATEGORIES = [
  "academic",
  "business",
  "finance",
  "legal",
  "policy",
  "technical",
] as const;

export type ActiveDocSheet = { doc: DocumentRow; mode: "meta" | "acl" | "versions" } | null;

export function DocumentSheets({
  sheetDoc,
  onClose,
  currentMemberId,
  directory,
  busy,
  onRunAction,
  onOpenVersionUrl,
  onSaved,
  bulkMetaOpen,
  selectedCount,
  onCloseBulkMeta,
  onApplyBulkMetadata,
}: {
  sheetDoc: ActiveDocSheet;
  onClose: () => void;
  currentMemberId?: string;
  directory: TenantDirectory | null;
  busy: boolean;
  onRunAction: (task: () => Promise<void>) => Promise<void>;
  onOpenVersionUrl: (url: string, filename: string) => void;
  onSaved: (message: string) => Promise<void>;
  bulkMetaOpen: boolean;
  selectedCount: number;
  onCloseBulkMeta: () => void;
  onApplyBulkMetadata: (draft: {
    category: string;
    tags: string;
    effective_date: string;
  }) => Promise<void>;
}) {
  const [metaDraft, setMetaDraft] = useState({
    title: "",
    category: "",
    tags: "",
    effective_date: "",
  });
  const [aclDepartments, setAclDepartments] = useState<string[]>([]);
  const [aclMembers, setAclMembers] = useState<string[]>([]);
  const [memberSearch, setMemberSearch] = useState("");
  const [bulkMetaDraft, setBulkMetaDraft] = useState({
    category: "",
    tags: "",
    effective_date: "",
  });

  useEffect(() => {
    if (!sheetDoc) return;
    if (sheetDoc.mode === "meta") {
      setMetaDraft({
        title: sheetDoc.doc.title,
        category: sheetDoc.doc.category || "",
        tags: sheetDoc.doc.tags?.join(", ") || "",
        effective_date: sheetDoc.doc.effective_date || "",
      });
    } else if (sheetDoc.mode === "acl") {
      const excluded = new Set([currentMemberId, sheetDoc.doc.owner_id].filter(Boolean));
      setAclDepartments(sheetDoc.doc.acl?.departments || []);
      setAclMembers((sheetDoc.doc.acl?.members || []).filter((id) => !excluded.has(id)));
      setMemberSearch("");
    }
  }, [sheetDoc, currentMemberId]);

  const { data: versionsList = [], isLoading: loadingVersions } = useQuery({
    queryKey: sheetDoc ? queryKeys.documentVersions(sheetDoc.doc.id) : ["documents", "versions", "idle"],
    queryFn: () => api<DocumentVersionRow[]>(`/v1/documents/${sheetDoc!.doc.id}/versions`),
    enabled: sheetDoc?.mode === "versions",
  });

  return (
    <>
      {/* Version History Sheet */}
      <Sheet
        open={sheetDoc?.mode === "versions"}
        onClose={onClose}
        title="Lịch sử phiên bản"
        description={sheetDoc?.doc.title}
      >
        {loadingVersions ? (
          <CardListSkeleton rows={3} />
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
                    <p className="truncate text-sm font-medium text-foreground">
                      {version.filename}
                    </p>
                    <p className="mt-0.5 font-mono text-xs text-muted-foreground">
                      #{versionsList.length - idx} · {formatMediaType(version.media_type)} · sha256:
                      {version.content_hash}
                    </p>
                  </div>
                  <StatusBadge value={version.status} />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap gap-1.5">
                    {version.is_active && <Badge variant="success">Đang sử dụng</Badge>}
                    {version.is_latest && !version.is_active && (
                      <Badge variant="info">Mới nhất</Badge>
                    )}
                  </div>
                  {version.url && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => onOpenVersionUrl(version.url!, version.filename)}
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
        onClose={onClose}
        title="Chỉnh sửa thông tin"
        description={sheetDoc?.doc.title}
      >
        {sheetDoc && (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void onRunAction(async () => {
                await api(
                  `/v1/documents/${sheetDoc.doc.id}/metadata`,
                  json("PATCH", {
                    title: metaDraft.title.trim() || undefined,
                    category: metaDraft.category.trim() || null,
                    tags: splitCsv(metaDraft.tags),
                    effective_date: metaDraft.effective_date || null,
                  }),
                );
                onClose();
                await onSaved("Đã cập nhật thông tin tài liệu.");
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
                    <option value={metaDraft.category}>
                      {formatDocumentCategory(metaDraft.category)}
                    </option>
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
              <Button variant="outline" onClick={onClose}>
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
        onClose={onClose}
        title="Phân quyền chia sẻ"
        description={sheetDoc?.doc.title}
      >
        {sheetDoc && (
          <form
            className="space-y-5"
            onSubmit={(e) => {
              e.preventDefault();
              void onRunAction(async () => {
                await api(
                  `/v1/documents/${sheetDoc.doc.id}/acl`,
                  json("PATCH", {
                    departments: aclDepartments,
                    members: aclMembers,
                  }),
                );
                onClose();
                await onSaved("Đã cập nhật phân quyền chia sẻ.");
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
              {directory ? (
                (() => {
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
                                <Badge variant="secondary">{member.department}</Badge>
                                <Badge variant="outline">{formatRole(member.role)}</Badge>
                              </div>
                            </div>
                          </label>
                        );
                      })}
                    </div>
                  );
                })()
              ) : (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Spinner className="h-3.5 w-3.5" /> Đang tải danh sách thành viên…
                </div>
              )}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={onClose}>
                Hủy
              </Button>
              <Button type="submit" disabled={busy}>
                {busy && <Spinner />} Lưu
              </Button>
            </div>
          </form>
        )}
      </Sheet>

      {/* Bulk Metadata Sheet */}
      <Sheet
        open={bulkMetaOpen}
        onClose={onCloseBulkMeta}
        title={`Chỉnh sửa cho ${selectedCount} tài liệu`}
        description="Áp dụng đồng loạt phân loại, thẻ và ngày hiệu lực cho các tài liệu đã chọn."
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void onApplyBulkMetadata(bulkMetaDraft).then(() => {
              setBulkMetaDraft({ category: "", tags: "", effective_date: "" });
            });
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
              onChange={(e) =>
                setBulkMetaDraft({ ...bulkMetaDraft, effective_date: e.target.value })
              }
            />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={onCloseBulkMeta}>
              Hủy
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Spinner />} Áp dụng
            </Button>
          </div>
        </form>
      </Sheet>
    </>
  );
}

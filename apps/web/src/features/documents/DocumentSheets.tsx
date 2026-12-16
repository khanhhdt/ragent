import { useEffect, useState, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, History, Share2, Tag, X } from "lucide-react";
import { api, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { DocumentRow, DocumentVersionRow, TenantDirectory } from "@/lib/types";
import {
  cn,
  formatDocumentCategory,
  formatMediaType,
  formatRole,
  toggleItem,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { Sheet } from "@/components/ui/sheet";
import { CardListSkeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

const DOCUMENT_CATEGORIES = [
  "academic",
  "business",
  "finance",
  "legal",
  "policy",
  "technical",
] as const;

export type DocDrawerTab = "meta" | "acl" | "versions";
export type ActiveDocSheet = { doc: DocumentRow; mode: DocDrawerTab } | null;

function TagChipInput({
  tags,
  onChange,
  placeholder = "Nhập thẻ rồi nhấn Enter…",
}: {
  tags: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
}) {
  const [draft, setDraft] = useState("");

  function commitTag(raw: string) {
    const parts = raw
      .split(",")
      .map((s) => s.trim().replace(/^#/, ""))
      .filter(Boolean);
    if (parts.length === 0) return;
    const merged = Array.from(new Set([...tags, ...parts]));
    onChange(merged);
    setDraft("");
  }

  function handleKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      commitTag(draft);
    } else if (e.key === "Backspace" && !draft && tags.length > 0) {
      onChange(tags.slice(0, -1));
    }
  }

  return (
    <div className="flex min-h-10 flex-wrap items-center gap-1.5 rounded-lg border border-input bg-background px-2.5 py-1.5 focus-within:outline-2 focus-within:outline-offset-0 focus-within:outline-ring">
      {tags.map((tag) => (
        <span
          key={tag}
          className="inline-flex items-center gap-1 rounded-full bg-primary-soft px-2.5 py-0.5 text-xs font-medium text-primary"
        >
          #{tag}
          <button
            type="button"
            aria-label={`Xóa thẻ ${tag}`}
            onClick={() => onChange(tags.filter((t) => t !== tag))}
            className="cursor-pointer rounded-full p-0.5 hover:bg-primary/15"
          >
            <X className="h-3 w-3" />
          </button>
        </span>
      ))}
      <input
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={handleKeyDown}
        onBlur={() => commitTag(draft)}
        placeholder={tags.length === 0 ? placeholder : "Thêm thẻ…"}
        className="min-w-[110px] flex-1 bg-transparent py-0.5 text-sm text-foreground placeholder:text-muted-foreground/75 focus:outline-none"
      />
    </div>
  );
}

export function DocumentSheets({
  sheetDoc,
  onClose,
  onTabChange,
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
  onTabChange: (tab: DocDrawerTab) => void;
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
    tags: string[];
    effective_date: string;
  }) => Promise<void>;
}) {
  const [metaDraft, setMetaDraft] = useState({
    title: "",
    category: "",
    tags: [] as string[],
    effective_date: "",
  });
  const [aclDepartments, setAclDepartments] = useState<string[]>([]);
  const [aclMembers, setAclMembers] = useState<string[]>([]);
  const [memberSearch, setMemberSearch] = useState("");
  const [bulkMetaDraft, setBulkMetaDraft] = useState({
    category: "",
    tags: [] as string[],
    effective_date: "",
  });

  useEffect(() => {
    if (!sheetDoc) return;
    const { doc } = sheetDoc;
    setMetaDraft({
      title: doc.title,
      category: doc.category || "",
      tags: doc.tags ? [...doc.tags] : [],
      effective_date: doc.effective_date || "",
    });
    const excluded = new Set([currentMemberId, doc.owner_id].filter(Boolean));
    setAclDepartments(doc.acl?.departments || []);
    setAclMembers((doc.acl?.members || []).filter((id) => !excluded.has(id)));
    setMemberSearch("");
  }, [sheetDoc?.doc.id, currentMemberId]);

  const { data: versionsList = [], isLoading: loadingVersions } = useQuery({
    queryKey: sheetDoc
      ? queryKeys.documentVersions(sheetDoc.doc.id)
      : ["documents", "versions", "idle"],
    queryFn: () => api<DocumentVersionRow[]>(`/v1/documents/${sheetDoc!.doc.id}/versions`),
    enabled: Boolean(sheetDoc) && sheetDoc?.mode === "versions",
  });

  return (
    <>
      {/* Unified Document Detail Drawer with Tabs */}
      <Sheet
        open={Boolean(sheetDoc)}
        onClose={onClose}
        title={sheetDoc?.doc.title || "Chi tiết tài liệu"}
        description={
          sheetDoc
            ? `${formatMediaType(sheetDoc.doc.media_type)}${sheetDoc.doc.category ? ` · ${formatDocumentCategory(sheetDoc.doc.category)}` : ""}`
            : undefined
        }
        className="max-w-lg"
      >
        {sheetDoc && (
          <Tabs
            value={sheetDoc.mode}
            onValueChange={(val) => onTabChange(val as DocDrawerTab)}
            className="space-y-4"
          >
            <TabsList className="w-full justify-start">
              <TabsTrigger value="meta" className="flex-1">
                <Tag className="h-3.5 w-3.5" /> Thông tin
              </TabsTrigger>
              {sheetDoc.doc.can_manage && (
                <TabsTrigger value="acl" className="flex-1">
                  <Share2 className="h-3.5 w-3.5" /> Phân quyền
                </TabsTrigger>
              )}
              <TabsTrigger value="versions" className="flex-1">
                <History className="h-3.5 w-3.5" /> Phiên bản
              </TabsTrigger>
            </TabsList>

            {/* Tab 1: Metadata / Overview */}
            <TabsContent value="meta">
              {sheetDoc.doc.can_manage ? (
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
                          tags: metaDraft.tags,
                          effective_date: metaDraft.effective_date || null,
                        }),
                      );
                      await onSaved("Đã cập nhật thông tin tài liệu.");
                    });
                  }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-muted/60 px-3 py-2.5 text-xs text-muted-foreground">
                    <span>Trạng thái lập chỉ mục</span>
                    <StatusBadge value={sheetDoc.doc.status} />
                  </div>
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
                        !(DOCUMENT_CATEGORIES as readonly string[]).includes(
                          metaDraft.category,
                        ) && (
                          <option value={metaDraft.category}>
                            {formatDocumentCategory(metaDraft.category)}
                          </option>
                        )}
                    </Select>
                  </label>
                  <div className="space-y-1.5 text-sm font-medium">
                    <span>Thẻ gắn nhãn</span>
                    <TagChipInput
                      tags={metaDraft.tags}
                      onChange={(next) => setMetaDraft({ ...metaDraft, tags: next })}
                    />
                  </div>
                  <label className="block space-y-1.5 text-sm font-medium">
                    <span>Ngày hiệu lực</span>
                    <Input
                      type="date"
                      value={metaDraft.effective_date}
                      onChange={(e) =>
                        setMetaDraft({ ...metaDraft, effective_date: e.target.value })
                      }
                    />
                  </label>
                  <div className="flex justify-end gap-2 pt-2">
                    <Button variant="outline" onClick={onClose}>
                      Đóng
                    </Button>
                    <Button type="submit" disabled={busy}>
                      {busy && <Spinner />} Lưu thay đổi
                    </Button>
                  </div>
                </form>
              ) : (
                <div className="space-y-4 text-sm">
                  <div className="flex items-center justify-between rounded-lg bg-muted/60 px-3 py-2.5 text-xs">
                    <span className="text-muted-foreground">Trạng thái</span>
                    <StatusBadge value={sheetDoc.doc.status} />
                  </div>
                  <dl className="space-y-3 rounded-xl border border-border p-4 text-xs">
                    <div className="flex justify-between gap-2">
                      <dt className="text-muted-foreground">Định dạng</dt>
                      <dd className="font-medium text-foreground">
                        {formatMediaType(sheetDoc.doc.media_type)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-muted-foreground">Phân loại</dt>
                      <dd className="font-medium text-foreground">
                        {sheetDoc.doc.category
                          ? formatDocumentCategory(sheetDoc.doc.category)
                          : "—"}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-muted-foreground">Ngày hiệu lực</dt>
                      <dd className="font-medium text-foreground">
                        {sheetDoc.doc.effective_date || "—"}
                      </dd>
                    </div>
                    {sheetDoc.doc.tags && sheetDoc.doc.tags.length > 0 && (
                      <div className="space-y-1.5 pt-1">
                        <dt className="text-muted-foreground">Thẻ</dt>
                        <dd className="flex flex-wrap gap-1.5">
                          {sheetDoc.doc.tags.map((tag) => (
                            <Badge key={tag} variant="secondary">
                              #{tag}
                            </Badge>
                          ))}
                        </dd>
                      </div>
                    )}
                  </dl>
                </div>
              )}
            </TabsContent>

            {/* Tab 2: ACL */}
            {sheetDoc.doc.can_manage && (
              <TabsContent value="acl">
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
                          if (m.id === currentMemberId || m.id === sheetDoc.doc.owner_id)
                            return false;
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
                                    onChange={() =>
                                      setAclMembers((prev) => toggleItem(prev, member.id))
                                    }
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
                      Đóng
                    </Button>
                    <Button type="submit" disabled={busy}>
                      {busy && <Spinner />} Lưu phân quyền
                    </Button>
                  </div>
                </form>
              </TabsContent>
            )}

            {/* Tab 3: Version History */}
            <TabsContent value="versions">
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
                            #{versionsList.length - idx} · {formatMediaType(version.media_type)} ·
                            sha256:{version.content_hash}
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
            </TabsContent>
          </Tabs>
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
              setBulkMetaDraft({ category: "", tags: [], effective_date: "" });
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
          <div className="space-y-1.5 text-sm font-medium">
            <span>Thẻ gắn nhãn</span>
            <TagChipInput
              tags={bulkMetaDraft.tags}
              onChange={(next) => setBulkMetaDraft({ ...bulkMetaDraft, tags: next })}
            />
          </div>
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

import { useMemo, useState } from "react";
import { Check, History, Pencil, Pin, PinOff, Search, SquarePen, Trash2, X } from "lucide-react";
import type { ConversationSummary } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";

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

type TimeBucket = "Đã ghim" | "Hôm nay" | "Hôm qua" | "7 ngày qua" | "Trước đó";

function bucketForItem(item: ConversationSummary): TimeBucket {
  if (item.pinned) return "Đã ghim";
  const date = new Date(item.updated_at);
  if (Number.isNaN(date.getTime())) return "Trước đó";
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const ts = date.getTime();
  if (ts >= startOfToday) return "Hôm nay";
  if (ts >= startOfToday - 86_400_000) return "Hôm qua";
  if (ts >= startOfToday - 7 * 86_400_000) return "7 ngày qua";
  return "Trước đó";
}

const BUCKET_ORDER: TimeBucket[] = ["Đã ghim", "Hôm nay", "Hôm qua", "7 ngày qua", "Trước đó"];

export function HistoryPanel({
  conversations,
  activeConversationId,
  search,
  onSearchChange,
  loading,
  inSheet = false,
  onNew,
  onSelect,
  onTogglePin,
  onRename,
  onRequestDelete,
}: {
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  search: string;
  onSearchChange: (value: string) => void;
  loading: boolean;
  inSheet?: boolean;
  onNew: () => void;
  onSelect: (id: string) => void;
  onTogglePin?: (item: ConversationSummary) => void;
  onRename?: (item: ConversationSummary, nextTitle: string) => Promise<void> | void;
  onRequestDelete: (item: ConversationSummary) => void;
}) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [savingRename, setSavingRename] = useState(false);

  const grouped = useMemo(() => {
    const map = new Map<TimeBucket, ConversationSummary[]>();
    for (const item of conversations) {
      const bucket = bucketForItem(item);
      const list = map.get(bucket) || [];
      list.push(item);
      map.set(bucket, list);
    }
    return BUCKET_ORDER.filter((b) => map.has(b)).map((bucket) => ({
      bucket,
      items: map.get(bucket)!,
    }));
  }, [conversations]);

  function startEdit(item: ConversationSummary) {
    setEditingId(item.id);
    setDraftTitle(item.title);
  }

  function cancelEdit() {
    setEditingId(null);
    setDraftTitle("");
  }

  async function commitEdit(item: ConversationSummary) {
    const cleaned = draftTitle.trim();
    if (!cleaned || cleaned === item.title || !onRename) {
      cancelEdit();
      return;
    }
    setSavingRename(true);
    try {
      await onRename(item, cleaned);
      cancelEdit();
    } finally {
      setSavingRename(false);
    }
  }

  return (
    <div className={cn("flex flex-col", !inSheet && "h-full min-h-0")}>
      <div className={cn("space-y-2", inSheet ? "pb-3" : "p-3")}>
        <Button
          variant="outline"
          size="sm"
          className="w-full justify-start gap-2 bg-card"
          onClick={onNew}
        >
          <SquarePen className="h-3.5 w-3.5" /> Phiên mới
        </Button>
        {(conversations.length > 0 || search.trim().length > 0) && (
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Tìm tiêu đề hoặc nội dung…"
              className="h-8 pl-8 pr-7 text-xs"
            />
            {search && (
              <button
                type="button"
                aria-label="Xóa tìm kiếm hội thoại"
                onClick={() => onSearchChange("")}
                className="absolute right-2 top-2 cursor-pointer text-muted-foreground hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        )}
      </div>

      <div className={cn(!inSheet && "flex-1 overflow-y-auto px-2 pb-3")}>
        {loading ? (
          <div className="space-y-2 px-1 py-2" role="status" aria-label="Đang tải lịch sử">
            {Array.from({ length: 5 }).map((_, idx) => (
              <div key={idx} className="space-y-1.5 rounded-lg px-2 py-2">
                <Skeleton className="h-3.5 w-4/5" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            ))}
          </div>
        ) : conversations.length === 0 && !search.trim() ? (
          <div className="px-3 py-8 text-center">
            <History className="mx-auto h-5 w-5 text-muted-foreground" />
            <p className="mt-2 text-xs font-medium text-foreground">Chưa có lịch sử</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Các cuộc trò chuyện của bạn sẽ xuất hiện tại đây.
            </p>
          </div>
        ) : grouped.length === 0 ? (
          <div className="px-3 py-8 text-center text-xs text-muted-foreground">
            Không tìm thấy hội thoại phù hợp.
          </div>
        ) : (
          <div className="space-y-3">
            {grouped.map(({ bucket, items }) => (
              <div key={bucket} className="space-y-0.5">
                <p className="flex items-center gap-1 px-2.5 pb-1 pt-1 text-xs font-medium text-muted-foreground">
                  {bucket === "Đã ghim" && <Pin className="h-3 w-3 text-primary" />}
                  {bucket}
                </p>
                {items.map((item) => {
                  const active = item.id === activeConversationId;
                  const isEditing = editingId === item.id;
                  return (
                    <div
                      key={item.id}
                      className={cn(
                        "group flex items-center gap-1 rounded-lg px-2.5 py-2 transition-colors",
                        active
                          ? "bg-primary-soft text-primary-soft-foreground"
                          : "text-foreground/90 hover:bg-muted/70",
                      )}
                    >
                      {isEditing ? (
                        <div className="flex min-w-0 flex-1 items-center gap-1">
                          <Input
                            value={draftTitle}
                            onChange={(e) => setDraftTitle(e.target.value)}
                            maxLength={160}
                            autoFocus
                            disabled={savingRename}
                            className="h-7 flex-1 px-2 text-xs"
                            aria-label="Đổi tên hội thoại"
                            onKeyDown={(e) => {
                              if (e.key === "Enter") {
                                e.preventDefault();
                                void commitEdit(item);
                              } else if (e.key === "Escape") {
                                e.preventDefault();
                                cancelEdit();
                              }
                            }}
                          />
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-6 w-6 shrink-0 text-success hover:bg-success/10"
                            disabled={savingRename}
                            aria-label="Lưu tên hội thoại"
                            onClick={() => void commitEdit(item)}
                          >
                            <Check className="h-3.5 w-3.5" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-6 w-6 shrink-0 text-muted-foreground"
                            disabled={savingRename}
                            aria-label="Hủy đổi tên"
                            onClick={cancelEdit}
                          >
                            <X className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      ) : (
                        <>
                          <button
                            type="button"
                            onClick={() => onSelect(item.id)}
                            className="min-w-0 flex-1 cursor-pointer text-left"
                          >
                            <p className="truncate text-xs font-medium leading-5">{item.title}</p>
                            <p className="truncate text-xs text-muted-foreground">
                              {item.message_count} lượt · {formatRelativeTime(item.updated_at)}
                            </p>
                          </button>

                          <div
                            className={cn(
                              "flex shrink-0 items-center gap-0.5 transition-opacity",
                              active || item.pinned
                                ? "opacity-100"
                                : "opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus-within:opacity-100",
                            )}
                          >
                            {onTogglePin && (
                              <Button
                                variant="ghost"
                                size="icon"
                                className={cn(
                                  "h-6 w-6",
                                  item.pinned
                                    ? "text-primary hover:bg-primary/10"
                                    : "text-muted-foreground hover:text-foreground",
                                )}
                                aria-label={
                                  item.pinned
                                    ? `Bỏ ghim hội thoại ${item.title}`
                                    : `Ghim hội thoại ${item.title}`
                                }
                                onClick={() => onTogglePin(item)}
                              >
                                {item.pinned ? (
                                  <PinOff className="h-3.5 w-3.5" />
                                ) : (
                                  <Pin className="h-3.5 w-3.5" />
                                )}
                              </Button>
                            )}
                            {onRename && (
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-6 w-6 text-muted-foreground hover:text-foreground"
                                aria-label={`Đổi tên hội thoại ${item.title}`}
                                onClick={() => startEdit(item)}
                              >
                                <Pencil className="h-3 w-3" />
                              </Button>
                            )}
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-6 w-6 text-muted-foreground hover:bg-danger/10 hover:text-danger"
                              aria-label={`Xóa hội thoại ${item.title}`}
                              onClick={() => onRequestDelete(item)}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

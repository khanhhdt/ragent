import { useMemo } from "react";
import { History, Search, SquarePen, Trash2 } from "lucide-react";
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

type TimeBucket = "Hôm nay" | "Hôm qua" | "7 ngày qua" | "Trước đó";

function bucketForDate(iso: string): TimeBucket {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Trước đó";
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const ts = date.getTime();
  if (ts >= startOfToday) return "Hôm nay";
  if (ts >= startOfToday - 86_400_000) return "Hôm qua";
  if (ts >= startOfToday - 7 * 86_400_000) return "7 ngày qua";
  return "Trước đó";
}

const BUCKET_ORDER: TimeBucket[] = ["Hôm nay", "Hôm qua", "7 ngày qua", "Trước đó"];

export function HistoryPanel({
  conversations,
  activeConversationId,
  search,
  onSearchChange,
  loading,
  inSheet = false,
  onNew,
  onSelect,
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
  onRequestDelete: (item: ConversationSummary) => void;
}) {
  const grouped = useMemo(() => {
    const q = search.trim().toLowerCase();
    const filtered = q
      ? conversations.filter((item) => item.title.toLowerCase().includes(q))
      : conversations;
    const map = new Map<TimeBucket, ConversationSummary[]>();
    for (const item of filtered) {
      const bucket = bucketForDate(item.updated_at);
      const list = map.get(bucket) || [];
      list.push(item);
      map.set(bucket, list);
    }
    return BUCKET_ORDER.filter((b) => map.has(b)).map((bucket) => ({
      bucket,
      items: map.get(bucket)!,
    }));
  }, [conversations, search]);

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
        {conversations.length > 0 && (
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Tìm hội thoại…"
              className="h-8 pl-8 text-xs"
            />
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
        ) : conversations.length === 0 ? (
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
                <p className="px-2.5 pb-1 pt-1 text-xs font-medium text-muted-foreground">
                  {bucket}
                </p>
                {items.map((item) => {
                  const active = item.id === activeConversationId;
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
                      <Button
                        variant="ghost"
                        size="icon"
                        className={cn(
                          "h-6 w-6 shrink-0 text-muted-foreground transition-opacity hover:bg-danger/10 hover:text-danger",
                          active
                            ? "opacity-100"
                            : "opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus-visible:opacity-100",
                        )}
                        aria-label={`Xóa hội thoại ${item.title}`}
                        onClick={() => onRequestDelete(item)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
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

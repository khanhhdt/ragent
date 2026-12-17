import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import {
  AlertTriangle,
  Bell,
  CheckCheck,
  CheckCircle2,
  Clock,
  FileCheck2,
  FileWarning,
  Share2,
  ShieldCheck,
  UserCheck,
  Workflow,
} from "lucide-react";
import { api } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { NotificationsResponse, UserNotificationItem } from "@/lib/types";
import { cn, errorMessage, formatRelativeTime } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, Spinner } from "@/components/ui/empty";
import { Sheet } from "@/components/ui/sheet";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SimpleTooltip } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/toast";

interface NotificationCenterProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

function notificationVisual(kind: UserNotificationItem["kind"]) {
  switch (kind) {
    case "approval_pending":
      return {
        icon: ShieldCheck,
        tone: "bg-warning/15 text-warning",
      };
    case "sla_warning":
      return {
        icon: Clock,
        tone: "bg-danger/15 text-danger",
      };
    case "approval_decided":
      return {
        icon: CheckCircle2,
        tone: "bg-primary/15 text-primary",
      };
    case "run_completed":
      return {
        icon: Workflow,
        tone: "bg-success/15 text-success",
      };
    case "run_failed":
      return {
        icon: AlertTriangle,
        tone: "bg-danger/15 text-danger",
      };
    case "delegation_granted":
      return {
        icon: UserCheck,
        tone: "bg-primary/15 text-primary",
      };
    case "document_ready":
      return {
        icon: FileCheck2,
        tone: "bg-success/15 text-success",
      };
    case "document_failed":
      return {
        icon: FileWarning,
        tone: "bg-danger/15 text-danger",
      };
    case "document_shared":
      return {
        icon: Share2,
        tone: "bg-primary/15 text-primary",
      };
    default:
      return {
        icon: Bell,
        tone: "bg-muted text-muted-foreground",
      };
  }
}

export function NotificationCenter({ open, onOpenChange }: NotificationCenterProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [filter, setFilter] = useState<"all" | "unread">("all");

  const { data, isLoading } = useQuery({
    queryKey: queryKeys.notifications,
    queryFn: () => api<NotificationsResponse>("/v1/notifications?limit=40"),
    refetchInterval: open ? 8_000 : 15_000,
  });

  const unreadCount = data?.unread_count ?? 0;
  const items = data?.items ?? [];
  const filteredItems = filter === "unread" ? items.filter((item) => !item.read) : items;

  const markReadMutation = useMutation({
    mutationFn: (id: string) => api<UserNotificationItem>(`/v1/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
      void queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
    },
  });

  const markAllMutation = useMutation({
    mutationFn: () => api<{ marked: number }>("/v1/notifications/read-all", { method: "POST" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
      void queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
      toast.success("Đã đánh dấu tất cả thông báo là đã đọc");
    },
    onError: (err) => toast.error(`Không thể cập nhật thông báo: ${errorMessage(err)}`),
  });

  function handleSelect(item: UserNotificationItem) {
    if (!item.read) {
      markReadMutation.mutate(item.id);
    }
    onOpenChange(false);
    if (item.link_path) {
      void navigate(item.link_path);
    }
  }

  return (
    <>
      <SimpleTooltip label={unreadCount > 0 ? `Thông báo (${unreadCount} chưa đọc)` : "Trung tâm thông báo"}>
        <Button
          variant="ghost"
          size="icon"
          className="relative h-9 w-9"
          onClick={() => onOpenChange(true)}
          aria-label={unreadCount > 0 ? `Thông báo (${unreadCount} chưa đọc)` : "Mở trung tâm thông báo"}
        >
          <Bell className="h-4 w-4" />
          {unreadCount > 0 && (
            <span className="absolute -right-0.5 -top-0.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-danger px-1 text-[10px] font-bold leading-none text-white ring-2 ring-card">
              {unreadCount > 99 ? "99+" : unreadCount}
            </span>
          )}
        </Button>
      </SimpleTooltip>

      <Sheet
        open={open}
        onClose={() => onOpenChange(false)}
        title="Trung tâm thông báo"
        description={
          unreadCount > 0
            ? `Bạn có ${unreadCount} thông báo chưa đọc.`
            : "Tất cả thông báo của bạn đã được cập nhật."
        }
        side="right"
      >
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Tabs value={filter} onValueChange={(v) => setFilter(v as "all" | "unread")}>
              <TabsList aria-label="Bộ lọc thông báo">
                <TabsTrigger value="all">
                  Tất cả
                  {items.length > 0 && (
                    <Badge variant="secondary" className="ml-1">
                      {items.length}
                    </Badge>
                  )}
                </TabsTrigger>
                <TabsTrigger value="unread">
                  Chưa đọc
                  {unreadCount > 0 && (
                    <Badge variant="destructive" className="ml-1">
                      {unreadCount}
                    </Badge>
                  )}
                </TabsTrigger>
              </TabsList>
            </Tabs>

            {unreadCount > 0 && (
              <Button
                variant="ghost"
                size="sm"
                className="h-8 gap-1.5 text-xs"
                disabled={markAllMutation.isPending}
                onClick={() => markAllMutation.mutate()}
              >
                <CheckCheck className="h-3.5 w-3.5" />
                Đọc tất cả
              </Button>
            )}
          </div>

          {isLoading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
              <Spinner /> Đang tải thông báo…
            </div>
          ) : filteredItems.length === 0 ? (
            <EmptyState
              icon={<Bell className="h-5 w-5" />}
              title={filter === "unread" ? "Không có thông báo chưa đọc" : "Chưa có thông báo nào"}
              description={
                filter === "unread"
                  ? "Bạn đã xem hết các cập nhật mới nhất."
                  : "Các thông báo về phê duyệt, tiến độ quy trình và tài liệu sẽ hiển thị tại đây."
              }
            />
          ) : (
            <div className="space-y-2">
              {filteredItems.map((item) => {
                const { icon: Icon, tone } = notificationVisual(item.kind);
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => handleSelect(item)}
                    className={cn(
                      "flex w-full cursor-pointer items-start gap-3 rounded-xl border p-3 text-left transition-colors",
                      item.read
                        ? "border-border/70 bg-card hover:bg-muted/50"
                        : "border-primary/25 bg-primary-soft/50 hover:bg-primary-soft/80",
                    )}
                  >
                    <span
                      className={cn(
                        "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg",
                        tone,
                      )}
                    >
                      <Icon className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-start justify-between gap-2">
                        <p
                          className={cn(
                            "text-sm leading-snug text-foreground",
                            !item.read ? "font-semibold" : "font-medium",
                          )}
                        >
                          {item.title}
                        </p>
                        {!item.read && (
                          <span
                            className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-primary"
                            aria-label="Chưa đọc"
                          />
                        )}
                      </div>
                      <p className="line-clamp-2 text-xs leading-relaxed text-muted-foreground">
                        {item.body}
                      </p>
                      <p className="text-[11px] text-muted-foreground/80">
                        {formatRelativeTime(item.created_at)}
                      </p>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </Sheet>
    </>
  );
}

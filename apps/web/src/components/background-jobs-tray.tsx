import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  Layers,
  RotateCcw,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { BackgroundJobItem, BackgroundJobsResponse } from "@/lib/types";
import { cn, errorMessage, formatRelativeTime } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";

const DISMISSED_KEY = "ragent_jobs_tray_dismissed_at";

export function BackgroundJobsTray() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const toast = useToast();

  const [expanded, setExpanded] = useState(true);
  const [dismissedAt, setDismissedAt] = useState<number>(() => {
    if (typeof window === "undefined") return 0;
    const saved = Number(sessionStorage.getItem(DISMISSED_KEY) || "0");
    return Number.isFinite(saved) ? saved : 0;
  });

  const prevStatusesRef = useRef<Map<string, string>>(new Map());

  const { data } = useQuery({
    queryKey: queryKeys.backgroundJobs,
    queryFn: () => api<BackgroundJobsResponse>("/v1/jobs?limit=15"),
    refetchInterval: (query) => {
      const current = query.state.data;
      return current && current.active_count > 0 ? 3_000 : 18_000;
    },
  });

  const activeCount = data?.active_count ?? 0;
  const items = data?.items ?? [];

  // Auto-refresh related views whenever a previously active job reaches terminal status
  useEffect(() => {
    if (!items.length) return;
    const prev = prevStatusesRef.current;
    let docFinished = false;
    let runFinished = false;
    let newlyActive = false;

    for (const item of items) {
      const oldStatus = prev.get(item.id);
      if ((item.status === "queued" || item.status === "running") && !oldStatus) {
        newlyActive = true;
      }
      if (
        (oldStatus === "queued" || oldStatus === "running") &&
        (item.status === "succeeded" || item.status === "failed")
      ) {
        if (item.kind === "ingest" || item.kind === "delete") {
          docFinished = true;
        } else if (item.kind === "workflow" || item.kind === "purchase") {
          runFinished = true;
        }
      }
      prev.set(item.id, item.status);
    }

    if (newlyActive) {
      setDismissedAt(0);
      sessionStorage.removeItem(DISMISSED_KEY);
    }
    if (docFinished) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.documentsAll });
      void queryClient.invalidateQueries({ queryKey: queryKeys.documentsSummary });
      void queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
      void queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
    }
    if (runFinished) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.agentRuns });
      void queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
      void queryClient.invalidateQueries({ queryKey: queryKeys.notifications });
    }
  }, [items, queryClient]);

  const retryMutation = useMutation({
    mutationFn: (jobId: string) => api(`/v1/jobs/${jobId}/retry`, { method: "POST" }),
    onSuccess: () => {
      toast.success("Đã đưa tác vụ vào hàng đợi xử lý lại");
      void queryClient.invalidateQueries({ queryKey: queryKeys.backgroundJobs });
      void queryClient.invalidateQueries({ queryKey: queryKeys.documentsAll });
    },
    onError: (err) => toast.error(`Không thể thử lại tác vụ: ${errorMessage(err)}`),
  });

  const visibleItems = items.filter((item) => {
    if (item.status === "queued" || item.status === "running") return true;
    const updatedMs = new Date(item.updated_at).getTime();
    if (dismissedAt > 0 && updatedMs <= dismissedAt) return false;
    // Show failed jobs from last 24h, and succeeded jobs from last 15 minutes
    const ageMs = Date.now() - updatedMs;
    if (item.status === "failed") return ageMs < 24 * 60 * 60_000;
    return ageMs < 15 * 60_000;
  });

  if (visibleItems.length === 0) return null;

  const failedCount = visibleItems.filter((j) => j.status === "failed").length;

  const headerTitle =
    activeCount > 0
      ? `Đang xử lý ${activeCount} tác vụ nền`
      : failedCount > 0
        ? `${failedCount} tác vụ xử lý lỗi`
        : `${visibleItems.length} tác vụ vừa hoàn tất`;

  function handleDismiss() {
    const now = Date.now();
    setDismissedAt(now);
    sessionStorage.setItem(DISMISSED_KEY, String(now));
  }

  function renderJobIcon(job: BackgroundJobItem) {
    if (job.status === "running") {
      return <Spinner className="h-4 w-4 text-primary" />;
    }
    if (job.status === "queued") {
      return <Clock className="h-4 w-4 text-muted-foreground" />;
    }
    if (job.status === "succeeded") {
      return <CheckCircle2 className="h-4 w-4 text-success" />;
    }
    return <AlertCircle className="h-4 w-4 text-danger" />;
  }

  return (
    <aside
      aria-label="Tiến trình xử lý nền"
      className="fixed bottom-4 right-4 z-40 w-[min(22rem,calc(100vw-2rem))] overflow-hidden rounded-xl border border-border bg-card shadow-pop"
    >
      <div className="flex items-center justify-between gap-2 border-b border-border/80 bg-muted/40 px-3.5 py-2.5">
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
        >
          {activeCount > 0 ? (
            <Spinner className="h-3.5 w-3.5 shrink-0 text-primary" />
          ) : failedCount > 0 ? (
            <AlertCircle className="h-3.5 w-3.5 shrink-0 text-danger" />
          ) : (
            <Layers className="h-3.5 w-3.5 shrink-0 text-success" />
          )}
          <span className="truncate text-xs font-semibold text-foreground">{headerTitle}</span>
        </button>

        <div className="flex items-center gap-0.5">
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => setExpanded((prev) => !prev)}
            aria-label={expanded ? "Thu gọn khay tác vụ" : "Mở rộng khay tác vụ"}
          >
            {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          </Button>
          {activeCount === 0 && (
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6"
              onClick={handleDismiss}
              aria-label="Ẩn khay tác vụ"
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>

      {expanded && (
        <div className="max-h-72 divide-y divide-border/60 overflow-y-auto">
          {visibleItems.map((job) => (
            <div key={job.id} className="flex items-start gap-2.5 px-3.5 py-2.5">
              <span className="mt-0.5 shrink-0">{renderJobIcon(job)}</span>
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex items-center justify-between gap-2">
                  <p className="truncate text-xs font-medium text-foreground" title={job.title}>
                    {job.title}
                  </p>
                  <span className="shrink-0 text-[11px] text-muted-foreground">
                    {formatRelativeTime(job.updated_at)}
                  </span>
                </div>
                <p
                  className={cn(
                    "truncate text-[11px]",
                    job.status === "failed" ? "text-danger" : "text-muted-foreground",
                  )}
                  title={job.error || `${job.stage} · ${job.subtitle}`}
                >
                  {job.status === "failed" && job.error
                    ? job.error
                    : `${job.stage} · ${job.subtitle}`}
                </p>
                <div className="flex items-center gap-2 pt-1">
                  {job.can_retry && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-6 gap-1 px-2 text-[11px]"
                      disabled={retryMutation.isPending}
                      onClick={() => retryMutation.mutate(job.id)}
                    >
                      <RotateCcw className="h-3 w-3" />
                      Thử lại
                    </Button>
                  )}
                  {job.link_path && (
                    <button
                      type="button"
                      onClick={() => void navigate(job.link_path!)}
                      className="inline-flex cursor-pointer items-center gap-1 text-[11px] font-medium text-primary hover:underline"
                    >
                      Xem chi tiết
                      <ExternalLink className="h-2.5 w-2.5" />
                    </button>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </aside>
  );
}

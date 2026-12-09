import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ArrowRight, RefreshCw, ShoppingCart, Ticket, Workflow } from "lucide-react";
import { api, json } from "@/lib/api";
import type { Run, WorkflowOption } from "@/lib/types";
import { cn, errorMessage } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { RunDetailsCard } from "./RunDetailsCard";

const ACTIVE_RUN_STATUSES = new Set([
  "queued",
  "running",
  "pending_approval",
  "approved",
  "rejected_pending",
]);

const STATUS_TABS = [
  { id: "all", label: "Tất cả" },
  { id: "pending_approval", label: "Chờ duyệt" },
  { id: "succeeded", label: "Hoàn tất" },
  { id: "other", label: "Từ chối / Lỗi" },
] as const;

export function AgentPage() {
  const [workflows, setWorkflows] = useState<WorkflowOption[]>([]);
  const [selected, setSelected] = useState("");
  const [request, setRequest] = useState("");
  const [runs, setRuns] = useState<Run[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [statusTab, setStatusTab] = useState<(typeof STATUS_TABS)[number]["id"]>("all");
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();

  const loadRuns = useCallback(async () => {
    const items = await api<Run[]>("/v1/agent/runs?limit=50");
    setRuns(items);
    setSelectedRunId((prev) => (prev && items.some((r) => r.id === prev) ? prev : items[0]?.id || ""));
    setLoadingRuns(false);
  }, []);

  useEffect(() => {
    void api<WorkflowOption[]>("/v1/agent/workflows")
      .then((items) => {
        setWorkflows(items);
        setSelected(items[0]?.id || "");
      })
      .catch((e) => setError(errorMessage(e)));
    void loadRuns().catch((e) => {
      setError(errorMessage(e));
      setLoadingRuns(false);
    });
  }, [loadRuns]);

  const hasActiveRun = useMemo(
    () => runs.some((item) => ACTIVE_RUN_STATUSES.has(item.status)),
    [runs],
  );

  useEffect(() => {
    if (!hasActiveRun) return;
    const poll = () => {
      if (document.visibilityState === "visible") {
        void loadRuns().catch(() => undefined);
      }
    };
    const timer = setInterval(poll, 2200);
    document.addEventListener("visibilitychange", poll);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [hasActiveRun, loadRuns]);

  async function handleRefreshRuns() {
    if (refreshing) return;
    setRefreshing(true);
    setError("");
    const started = Date.now();
    try {
      await loadRuns();
      const elapsed = Date.now() - started;
      if (elapsed < 300) {
        await new Promise((resolve) => setTimeout(resolve, 300 - elapsed));
      }
      toast.info("Đã làm mới danh sách yêu cầu.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setRefreshing(false);
    }
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!selected || !request.trim()) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<{ id: string }>(
        "/v1/agent/runs",
        json("POST", { workflow_id: selected, input: { request } }),
      );
      setRequest("");
      setSelectedRunId(result.id);
      await loadRuns();
      toast.success("Đã gửi yêu cầu nghiệp vụ.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  const filteredRuns = useMemo(() => {
    if (statusTab === "all") return runs;
    if (statusTab === "other") {
      return runs.filter((r) =>
        ["rejected", "rejected_pending", "denied", "failed", "needs_reconciliation"].includes(r.status),
      );
    }
    return runs.filter((r) => r.status === statusTab);
  }, [runs, statusTab]);

  const activeRun =
    filteredRuns.find((r) => r.id === selectedRunId) ||
    runs.find((r) => r.id === selectedRunId) ||
    filteredRuns[0] ||
    null;

  return (
    <div className="space-y-5">
      <Card className="p-5">
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Chọn quy trình nghiệp vụ
            </span>
            <div className="grid gap-2.5 sm:grid-cols-2">
              {workflows.map((wf) => {
                const Icon = wf.id === "purchase" ? ShoppingCart : Ticket;
                const active = selected === wf.id;
                return (
                  <button
                    key={wf.id}
                    type="button"
                    onClick={() => setSelected(wf.id)}
                    className={cn(
                      "flex cursor-pointer items-center gap-3 rounded-xl border p-3.5 text-left transition-colors",
                      active
                        ? "border-primary bg-accent/60"
                        : "border-border bg-card hover:border-primary/40 hover:bg-muted/40",
                    )}
                  >
                    <span
                      className={cn(
                        "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg",
                        active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                      )}
                    >
                      <Icon className="h-4 w-4" />
                    </span>
                    <div>
                      <strong className="block text-sm font-semibold">{wf.title}</strong>
                      <span className="text-xs text-muted-foreground">
                        {wf.id === "purchase"
                          ? "Kiểm tồn kho, tạo đề xuất & chờ quản lý duyệt"
                          : "Tham chiếu tài liệu IT nội bộ & mở ticket có duyệt"}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="agent-request-input"
              className="text-xs font-semibold uppercase tracking-wide text-muted-foreground"
            >
              Mô tả yêu cầu
            </label>
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                id="agent-request-input"
                value={request}
                maxLength={2000}
                onChange={(e) => setRequest(e.target.value)}
                placeholder={
                  selected === "purchase"
                    ? "Ví dụ: Mua 2 máy LAP-100"
                    : "Ví dụ: Máy tính không kết nối được VPN"
                }
                className="h-10 flex-1"
              />
              <Button type="submit" size="lg" disabled={busy || !selected || !request.trim()}>
                {busy ? <Spinner /> : null}
                Gửi yêu cầu <ArrowRight className="h-4 w-4" />
              </Button>
            </div>
          </div>

          <ErrorAlert error={error} />
        </form>
      </Card>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {STATUS_TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setStatusTab(item.id)}
                className={cn(
                  "cursor-pointer rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                  statusTab === item.id
                    ? "bg-primary text-primary-foreground"
                    : "bg-muted text-muted-foreground hover:text-foreground",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
          <Button variant="ghost" size="sm" disabled={refreshing} onClick={() => void handleRefreshRuns()}>
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
            {refreshing ? "Đang tải…" : "Làm mới"}
          </Button>
        </div>

        {loadingRuns ? (
          <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
            <Spinner /> Đang tải lịch sử yêu cầu…
          </div>
        ) : filteredRuns.length === 0 ? (
          <EmptyState
            icon={<Workflow className="h-5 w-5" />}
            title={runs.length === 0 ? "Chưa có yêu cầu nào" : "Không có yêu cầu ở trạng thái này"}
            description={
              runs.length === 0
                ? "Chọn quy trình phía trên và gửi yêu cầu đầu tiên để theo dõi tiến trình tự động."
                : "Chọn bộ lọc trạng thái khác để xem các yêu cầu trước đó."
            }
          />
        ) : (
          <div className="grid items-start gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
            <Card className="divide-y divide-border overflow-hidden">
              {filteredRuns.map((item) => {
                const isSelected = activeRun?.id === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setSelectedRunId(item.id)}
                    className={cn(
                      "flex w-full cursor-pointer flex-col gap-1.5 p-3.5 text-left transition-colors",
                      isSelected ? "bg-accent/70" : "hover:bg-muted/45",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Badge variant="outline" className="text-[11px]">
                        {item.workflow_id || "workflow"}
                      </Badge>
                      <StatusBadge value={item.status} />
                    </div>
                    <p className="line-clamp-2 text-sm font-medium text-foreground">{item.request}</p>
                  </button>
                );
              })}
            </Card>
            <div>{activeRun && <RunDetailsCard run={activeRun} />}</div>
          </div>
        )}
      </div>
    </div>
  );
}

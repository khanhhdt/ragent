import { useCallback, useEffect, useMemo, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  ArrowRight,
  CalendarDays,
  FileCheck2,
  FileSignature,
  FileText,
  KeyRound,
  Package,
  RefreshCw,
  ShoppingCart,
  Sparkles,
  Ticket,
  UserPlus,
  Wallet,
  Workflow,
} from "lucide-react";
import { api, json } from "@/lib/api";
import type { AttachmentItem, CatalogItem, DocumentRow, Profile, Run, WorkflowOption, WorkflowRouteSuggestion } from "@/lib/types";
import { cn, errorMessage, formatCurrency, formatWorkflow } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Textarea } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { RunDetailsCard } from "./RunDetailsCard";

const ACTIVE_RUN_STATUSES = new Set([
  "queued",
  "running",
  "pending_approval",
  "approved",
  "rejected_pending",
]);

const BASE_STATUS_TABS = [
  { id: "all", label: "Tất cả" },
  { id: "pending_approval", label: "Chờ duyệt" },
  { id: "succeeded", label: "Hoàn tất" },
  { id: "other", label: "Từ chối / Hết hạn / Lỗi" },
] as const;

type StatusTabId = (typeof BASE_STATUS_TABS)[number]["id"] | "reconciliation";

const WORKFLOW_ICONS: Record<string, typeof Workflow> = {
  purchase: ShoppingCart,
  "it-ticket": Ticket,
  "expense-claim": Wallet,
  "leave-request": CalendarDays,
  "access-request": KeyRound,
  "document-publish": FileCheck2,
  onboarding: UserPlus,
  "vendor-contract": FileSignature,
};

const QUICK_PROMPTS: Record<string, string[]> = {
  "expense-claim": [
    "Hoàn ứng 1,2 triệu tiếp khách tại nhà hàng ABC ngày 12/12",
    "Thanh toán 6,5 triệu vé máy bay công tác Đà Nẵng (không có hóa đơn)",
  ],
  "leave-request": [
    "Xin nghỉ phép năm từ 20/12 đến 22/12 để về quê",
    "Xin nghỉ phép năm 6 ngày từ 05/01 để du lịch cùng gia đình",
  ],
  "access-request": [
    "Xin quyền đọc database staging trong 7 ngày để kiểm thử",
    "Xin quyền admin AWS Production trong 14 ngày để xử lý sự cố",
  ],
  onboarding: [
    "Onboarding Nguyễn Văn A, vị trí Backend Engineer, phòng ops, nhận việc 01/01",
    "Onboarding Trần Thị B, vị trí Kế toán tổng hợp, phòng finance, nhận việc 15/01",
  ],
  "vendor-contract": [
    "Duyệt hợp đồng nhà cung cấp CloudVN dịch vụ giám sát giá trị 30 triệu trong 12 tháng, đã có NDA",
    "Duyệt hợp đồng nhà cung cấp FPT Cloud dịch vụ hạ tầng giá trị 80 triệu trong 24 tháng, chưa có NDA",
  ],
};

export function AgentPage({ profile }: { profile?: Profile }) {
  const [workflows, setWorkflows] = useState<WorkflowOption[]>([]);
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [readyDocs, setReadyDocs] = useState<DocumentRow[]>([]);
  const [selected, setSelected] = useState("");
  const [request, setRequest] = useState("");
  const [routeHint, setRouteHint] = useState<WorkflowRouteSuggestion | null>(null);
  const [routing, setRouting] = useState(false);
  const [runs, setRuns] = useState<Run[]>([]);
  const [reconciliationRuns, setReconciliationRuns] = useState<Run[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [statusTab, setStatusTab] = useState<StatusTabId>("all");
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [reconcilingId, setReconcilingId] = useState<string | null>(null);
  const [uploadingId, setUploadingId] = useState<string | null>(null);
  const [resubmittingId, setResubmittingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const toast = useToast();

  const canReconcile = profile?.role === "admin" || profile?.role === "operator";

  const statusTabs = useMemo(() => {
    const base: { id: StatusTabId; label: string; count?: number }[] = [...BASE_STATUS_TABS];
    if (canReconcile) {
      base.push({
        id: "reconciliation",
        label: "Cần đối soát",
        count: reconciliationRuns.length,
      });
    }
    return base;
  }, [canReconcile, reconciliationRuns.length]);

  const loadRuns = useCallback(async () => {
    const items = await api<Run[]>("/v1/agent/runs?limit=50");
    setRuns(items);
    if (canReconcile) {
      const recon = await api<Run[]>("/v1/agent/runs?scope=reconciliation&limit=50").catch(() => []);
      setReconciliationRuns(recon);
    }
    setSelectedRunId((prev) => (prev && items.some((r) => r.id === prev) ? prev : items[0]?.id || ""));
    setLoadingRuns(false);
  }, [canReconcile]);

  useEffect(() => {
    void api<WorkflowOption[]>("/v1/agent/workflows")
      .then((items) => {
        setWorkflows(items);
        setSelected(items[0]?.id || "");
      })
      .catch((e) => setError(errorMessage(e)));
    void api<CatalogItem[]>("/v1/agent/catalog")
      .then((items) => setCatalog(items))
      .catch(() => setCatalog([]));
    if (profile?.features.rag) {
      void api<DocumentRow[]>("/v1/documents?status=ready&limit=10")
        .then((items) => setReadyDocs(items.filter((doc) => doc.can_manage && !doc.source_id)))
        .catch(() => setReadyDocs([]));
    }
    void loadRuns().catch((e) => {
      setError(errorMessage(e));
      setLoadingRuns(false);
    });
  }, [loadRuns, profile?.features.rag]);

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

  async function handleAutoRoute() {
    if (!request.trim() || routing) return;
    setRouting(true);
    setError("");
    try {
      const suggestion = await api<WorkflowRouteSuggestion>(
        "/v1/agent/route",
        json("POST", { request: request.trim() }),
      );
      setRouteHint(suggestion);
      if (workflows.some((wf) => wf.id === suggestion.workflow_id)) {
        setSelected(suggestion.workflow_id);
      }
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setRouting(false);
    }
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!selected || !request.trim()) return;
    setBusy(true);
    setError("");
    try {
      const idempotencyKey =
        typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const result = await api<{ id: string }>("/v1/agent/runs", {
        ...json("POST", { workflow_id: selected, input: { request } }),
        headers: { "Idempotency-Key": idempotencyKey },
      });
      setRequest("");
      setRouteHint(null);
      setSelectedRunId(result.id);
      if (statusTab === "reconciliation") setStatusTab("all");
      await loadRuns();
      toast.success("Đã gửi yêu cầu nghiệp vụ.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleCancel(runId: string) {
    setCancellingId(runId);
    setError("");
    try {
      await api<Run>(`/v1/agent/runs/${runId}/cancel`, { method: "POST" });
      await loadRuns();
      toast.info("Đã hủy yêu cầu nghiệp vụ.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setCancellingId(null);
    }
  }

  async function handleReconcile(runId: string) {
    setReconcilingId(runId);
    setError("");
    try {
      const updated = await api<Run>(`/v1/agent/runs/${runId}/reconcile`, { method: "POST" });
      await loadRuns();
      toast.success(
        updated.status === "succeeded"
          ? "Đối soát thành công: đã tìm thấy biên nhận ở hệ thống đích."
          : "Đối soát hoàn tất: hệ thống đích chưa tạo đơn/ticket.",
      );
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setReconcilingId(null);
    }
  }

  async function handleUploadAttachment(runId: string, file: File, kind: AttachmentItem["kind"]) {
    setUploadingId(runId);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("kind", kind);
      await api<AttachmentItem>(`/v1/agent/runs/${runId}/attachments`, { method: "POST", body: form });
      await loadRuns();
      toast.success(`Đã đính kèm chứng từ "${file.name}".`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setUploadingId(null);
    }
  }

  async function handleResubmit(runId: string, updatedRequest: string) {
    setResubmittingId(runId);
    setError("");
    try {
      await api<Run>(`/v1/agent/runs/${runId}/resubmit`, json("POST", { request: updatedRequest }));
      await loadRuns();
      toast.success("Đã gửi duyệt lại yêu cầu.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setResubmittingId(null);
    }
  }

  const activeWorkflow = workflows.find((wf) => wf.id === selected);
  const samplePrompts = QUICK_PROMPTS[selected] || [];

  const filteredRuns = useMemo(() => {
    if (statusTab === "reconciliation") return reconciliationRuns;
    if (statusTab === "all") return runs;
    if (statusTab === "pending_approval") {
      return runs.filter((r) => r.status === "pending_approval" || r.status === "changes_requested");
    }
    if (statusTab === "other") {
      return runs.filter((r) =>
        ["rejected", "rejected_pending", "denied", "failed", "expired", "cancelled", "needs_reconciliation"].includes(
          r.status,
        ),
      );
    }
    return runs.filter((r) => r.status === statusTab);
  }, [runs, reconciliationRuns, statusTab]);

  const activeRun =
    filteredRuns.find((r) => r.id === selectedRunId) ||
    filteredRuns[0] ||
    null;

  return (
    <div className="space-y-5">
      <Card className="p-5">
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <span className="text-xs font-medium text-muted-foreground">
              Chọn quy trình nghiệp vụ ({workflows.length})
            </span>
            <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
              {workflows.map((wf) => {
                const Icon = WORKFLOW_ICONS[wf.id] || Workflow;
                const active = selected === wf.id;
                const suggested = routeHint?.workflow_id === wf.id;
                return (
                  <button
                    key={wf.id}
                    type="button"
                    onClick={() => {
                      setSelected(wf.id);
                      setRouteHint(null);
                    }}
                    className={cn(
                      "flex cursor-pointer items-start gap-3 rounded-xl border p-3 text-left transition-colors",
                      active
                        ? "border-primary bg-primary-soft/60 ring-1 ring-primary/20"
                        : "border-border bg-card hover:border-primary/40 hover:bg-muted/40",
                    )}
                  >
                    <span
                      className={cn(
                        "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg",
                        active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                      )}
                    >
                      <Icon className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <strong className="truncate text-sm font-semibold text-foreground">{wf.title}</strong>
                        {suggested && (
                          <Badge variant="default" className="shrink-0">
                            <Sparkles className="h-3 w-3" /> Gợi ý
                          </Badge>
                        )}
                      </div>
                      <span className="mt-0.5 line-clamp-2 block text-xs text-muted-foreground">
                        {wf.description || wf.id}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {selected === "purchase" && catalog.length > 0 && (
            <div className="space-y-1.5">
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Package className="h-3.5 w-3.5" />
                Danh mục kho sẵn có (bấm để điền nhanh)
              </span>
              <div className="flex flex-wrap gap-2">
                {catalog.map((item) => (
                  <button
                    key={item.sku}
                    type="button"
                    onClick={() => setRequest(`Mua 1 ${item.name} (${item.sku})`)}
                    className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-border bg-muted/35 px-2.5 py-1.5 text-xs transition-colors hover:border-primary/40 hover:bg-muted/70"
                  >
                    <code className="font-mono font-semibold text-primary">{item.sku}</code>
                    <span className="text-foreground">{item.name}</span>
                    <span className="text-muted-foreground">
                      {formatCurrency(item.unit_price_cents, item.currency)} · còn {item.on_hand}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {selected === "document-publish" && readyDocs.length > 0 && (
            <div className="space-y-1.5">
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <FileText className="h-3.5 w-3.5" />
                Tài liệu của bạn đang sẵn sàng (bấm để chọn nhanh)
              </span>
              <div className="flex flex-wrap gap-2">
                {readyDocs.slice(0, 6).map((doc) => (
                  <button
                    key={doc.id}
                    type="button"
                    onClick={() => setRequest(`Ban hành tài liệu ${doc.title} cho phòng ${profile?.department || "ops"}`)}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border bg-muted/35 px-2.5 py-1.5 text-xs transition-colors hover:border-primary/40 hover:bg-muted/70"
                  >
                    <FileText className="h-3.5 w-3.5 text-primary" />
                    <span className="max-w-[220px] truncate font-medium text-foreground">{doc.title}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {samplePrompts.length > 0 && (
            <div className="space-y-1.5">
              <span className="text-xs font-medium text-muted-foreground">
                Mẫu yêu cầu nhanh
              </span>
              <div className="flex flex-wrap gap-2">
                {samplePrompts.map((sample) => (
                  <button
                    key={sample}
                    type="button"
                    onClick={() => setRequest(sample)}
                    className="cursor-pointer rounded-lg border border-border bg-muted/35 px-2.5 py-1.5 text-left text-xs text-foreground transition-colors hover:border-primary/40 hover:bg-muted/70"
                  >
                    {sample}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="agent-request-input"
                className="text-xs font-medium text-muted-foreground"
              >
                Mô tả yêu cầu
              </label>
              <span className="text-xs text-muted-foreground">Ctrl/Cmd + Enter để gửi nhanh</span>
            </div>
            <Textarea
              id="agent-request-input"
              rows={2}
              value={request}
              maxLength={2000}
              onChange={(e) => {
                setRequest(e.target.value);
                setRouteHint(null);
              }}
              onKeyDown={(e: KeyboardEvent<HTMLTextAreaElement>) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !busy && selected && request.trim()) {
                  e.preventDefault();
                  void handleSubmit(e as unknown as FormEvent);
                }
              }}
              placeholder={activeWorkflow?.placeholder || "Nhập mô tả chi tiết yêu cầu nghiệp vụ của bạn…"}
              className="min-h-[76px]"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0 flex-1">
                {routeHint && (
                  <p className="text-xs text-muted-foreground">
                    Đã chọn{" "}
                    <strong className="text-primary">
                      {workflows.find((w) => w.id === routeHint.workflow_id)?.title ||
                        formatWorkflow(routeHint.workflow_id)}
                    </strong>{" "}
                    (độ tin cậy {Math.round(routeHint.confidence * 100)}%): {routeHint.reason}
                  </p>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {workflows.length > 1 && (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={routing || !request.trim()}
                    onClick={() => void handleAutoRoute()}
                    title="Tự động gợi ý quy trình phù hợp nhất từ mô tả"
                  >
                    {routing ? <Spinner /> : <Sparkles className="h-4 w-4 text-primary" />}
                    Gợi ý luồng
                  </Button>
                )}
                <Button type="submit" disabled={busy || !selected || !request.trim()}>
                  {busy ? <Spinner /> : null}
                  Gửi yêu cầu <ArrowRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          </div>

          <ErrorAlert error={error} />
        </form>
      </Card>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {statusTabs.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setStatusTab(item.id)}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                  statusTab === item.id
                    ? "bg-primary text-primary-foreground"
                    : "bg-muted text-muted-foreground hover:text-foreground",
                )}
              >
                {item.label}
                {typeof item.count === "number" && item.count > 0 && (
                  <span
                    className={cn(
                      "rounded-full px-1.5 text-xs font-semibold",
                      statusTab === item.id
                        ? "bg-white/20 text-primary-foreground"
                        : "bg-warning/15 text-warning",
                    )}
                  >
                    {item.count}
                  </span>
                )}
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
            title={
              statusTab === "reconciliation"
                ? "Không có yêu cầu nào cần đối soát"
                : runs.length === 0
                  ? "Chưa có yêu cầu nào"
                  : "Không có yêu cầu ở trạng thái này"
            }
            description={
              statusTab === "reconciliation"
                ? "Mọi hành động thực thi với hệ thống đích đều đã đồng bộ trạng thái."
                : runs.length === 0
                  ? "Chọn quy trình phía trên và gửi yêu cầu đầu tiên để theo dõi tiến trình tự động."
                  : "Chọn bộ lọc trạng thái khác để xem các yêu cầu trước đó."
            }
          />
        ) : (
          <div className="grid items-start gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
            <Card className="divide-y divide-border overflow-hidden">
              {filteredRuns.map((item) => {
                const isSelected = activeRun?.id === item.id;
                const WfIcon = (item.workflow_id && WORKFLOW_ICONS[item.workflow_id]) || Workflow;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setSelectedRunId(item.id)}
                    className={cn(
                      "flex w-full cursor-pointer flex-col gap-1.5 p-3.5 text-left transition-colors",
                      isSelected ? "bg-primary-soft/60" : "hover:bg-muted/45",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Badge variant="outline">
                        <WfIcon className="h-3 w-3 text-primary" />
                        {formatWorkflow(item.workflow_id)}
                      </Badge>
                      <StatusBadge value={item.status} />
                    </div>
                    <p className="line-clamp-2 text-sm font-medium text-foreground">{item.request}</p>
                    {item.created_at && (
                      <span className="text-xs text-muted-foreground">
                        {new Date(item.created_at).toLocaleString("vi-VN")}
                      </span>
                    )}
                  </button>
                );
              })}
            </Card>
            <div>
              {activeRun && (
                <RunDetailsCard
                  run={activeRun}
                  canCancel={statusTab !== "reconciliation"}
                  cancelling={cancellingId === activeRun.id}
                  onCancel={() => void handleCancel(activeRun.id)}
                  canReconcile={canReconcile}
                  reconciling={reconcilingId === activeRun.id}
                  onReconcile={() => void handleReconcile(activeRun.id)}
                  canUploadAttachment={statusTab !== "reconciliation"}
                  uploadingAttachment={uploadingId === activeRun.id}
                  onUploadAttachment={(file, kind) => void handleUploadAttachment(activeRun.id, file, kind)}
                  canResubmit={statusTab !== "reconciliation"}
                  resubmitting={resubmittingId === activeRun.id}
                  onResubmit={(updatedRequest) => void handleResubmit(activeRun.id, updatedRequest)}
                />
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

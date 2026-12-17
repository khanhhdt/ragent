import { useEffect, useMemo, useState, type FormEvent, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router";
import {
  ArrowRight,
  CalendarDays,
  FileCheck2,
  FileSignature,
  FileText,
  KeyRound,
  Package,
  Plus,
  RefreshCw,
  Search,
  ShoppingCart,
  Sparkles,
  Ticket,
  UserPlus,
  Wallet,
  Workflow,
} from "lucide-react";
import { api, json } from "@/lib/api";
import { clearDraft, readDraft, writeDraft } from "@/lib/preferences";
import { queryKeys } from "@/lib/query";
import type {
  AttachmentItem,
  CatalogItem,
  DocumentRow,
  Profile,
  Run,
  WorkflowOption,
  WorkflowRouteSuggestion,
} from "@/lib/types";
import { cn, errorMessage, formatCurrency, formatWorkflow } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Textarea } from "@/components/ui/input";
import { CardListSkeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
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
  { id: "other", label: "Từ chối / Lỗi" },
] as const;

type StatusTabId = (typeof BASE_STATUS_TABS)[number]["id"] | "reconciliation";

export const WORKFLOW_ICONS: Record<string, typeof Workflow> = {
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
  const { runId: routeRunId } = useParams<{ runId?: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const toast = useToast();

  const [createOpen, setCreateOpen] = useState(false);
  const [selected, setSelected] = useState("");
  const [request, setRequest] = useState(() => readDraft("agent-request"));
  const [routeHint, setRouteHint] = useState<WorkflowRouteSuggestion | null>(null);
  const [routing, setRouting] = useState(false);
  const [statusTab, setStatusTab] = useState<StatusTabId>("all");
  const [runSearch, setRunSearch] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [reconcilingId, setReconcilingId] = useState<string | null>(null);
  const [uploadingId, setUploadingId] = useState<string | null>(null);
  const [resubmittingId, setResubmittingId] = useState<string | null>(null);
  const [error, setError] = useState("");

  const canReconcile = profile?.role === "admin" || profile?.role === "operator";

  const { data: workflows = [] } = useQuery({
    queryKey: queryKeys.agentWorkflows,
    queryFn: () => api<WorkflowOption[]>("/v1/agent/workflows"),
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!selected && workflows.length > 0) {
      setSelected(workflows[0].id);
    }
  }, [workflows, selected]);

  useEffect(() => {
    writeDraft("agent-request", request);
  }, [request]);

  const { data: catalog = [] } = useQuery({
    queryKey: queryKeys.agentCatalog,
    queryFn: () => api<CatalogItem[]>("/v1/agent/catalog").catch(() => []),
    staleTime: 60_000,
  });

  const { data: readyDocs = [] } = useQuery({
    queryKey: queryKeys.agentReadyDocs,
    queryFn: async () => {
      const items = await api<DocumentRow[]>("/v1/documents?status=ready&limit=10").catch(() => []);
      return items.filter((doc) => doc.can_manage && !doc.source_id);
    },
    enabled: Boolean(profile?.features.rag),
  });

  const runsQuery = useQuery({
    queryKey: queryKeys.agentRuns,
    queryFn: () => api<Run[]>("/v1/agent/runs?limit=50"),
    refetchInterval: (query) => {
      const items = query.state.data;
      return items && items.some((r) => ACTIVE_RUN_STATUSES.has(r.status)) ? 2200 : false;
    },
  });

  const reconciliationQuery = useQuery({
    queryKey: queryKeys.agentReconciliation,
    queryFn: () => api<Run[]>("/v1/agent/runs?scope=reconciliation&limit=50").catch(() => []),
    enabled: canReconcile,
    refetchInterval: (query) => {
      const items = query.state.data;
      return items && items.length > 0 ? 5000 : false;
    },
  });

  const runs = runsQuery.data ?? [];
  const reconciliationRuns = reconciliationQuery.data ?? [];
  const loadingRuns = runsQuery.isLoading;
  const queryError = runsQuery.error ? errorMessage(runsQuery.error) : "";

  const pendingCount = useMemo(
    () => runs.filter((r) => r.status === "pending_approval" || r.status === "changes_requested").length,
    [runs],
  );

  const statusTabs = useMemo(() => {
    const base: { id: StatusTabId; label: string; count?: number }[] = [
      { id: "all", label: "Tất cả", count: runs.length || undefined },
      { id: "pending_approval", label: "Chờ duyệt", count: pendingCount || undefined },
      { id: "succeeded", label: "Hoàn tất" },
      { id: "other", label: "Từ chối / Lỗi" },
    ];
    if (canReconcile) {
      base.push({
        id: "reconciliation",
        label: "Cần đối soát",
        count: reconciliationRuns.length || undefined,
      });
    }
    return base;
  }, [canReconcile, reconciliationRuns.length, runs.length, pendingCount]);

  async function invalidateRuns() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.agentRuns }),
      canReconcile
        ? queryClient.invalidateQueries({ queryKey: queryKeys.agentReconciliation })
        : Promise.resolve(),
      queryClient.invalidateQueries({ queryKey: queryKeys.approvals("pending") }),
      queryClient.invalidateQueries({ queryKey: queryKeys.backgroundJobs }),
      queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary }),
      queryClient.invalidateQueries({ queryKey: queryKeys.notifications }),
    ]);
  }

  async function handleRefreshRuns() {
    if (refreshing) return;
    setRefreshing(true);
    setError("");
    const started = Date.now();
    try {
      await invalidateRuns();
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
      clearDraft("agent-request");
      setRouteHint(null);
      setCreateOpen(false);
      if (statusTab === "reconciliation") setStatusTab("all");
      void navigate(`/requests/${result.id}`);
      await invalidateRuns();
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
      await invalidateRuns();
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
      await invalidateRuns();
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

  async function handleUploadAttachment(
    runId: string,
    file: File,
    kind: AttachmentItem["kind"],
  ) {
    setUploadingId(runId);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("kind", kind);
      await api<AttachmentItem>(`/v1/agent/runs/${runId}/attachments`, {
        method: "POST",
        body: form,
      });
      await invalidateRuns();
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
      await invalidateRuns();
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
    let base: Run[];
    if (statusTab === "reconciliation") base = reconciliationRuns;
    else if (statusTab === "all") base = runs;
    else if (statusTab === "pending_approval") {
      base = runs.filter(
        (r) => r.status === "pending_approval" || r.status === "changes_requested",
      );
    } else if (statusTab === "other") {
      base = runs.filter((r) =>
        [
          "rejected",
          "rejected_pending",
          "denied",
          "failed",
          "expired",
          "cancelled",
          "needs_reconciliation",
        ].includes(r.status),
      );
    } else {
      base = runs.filter((r) => r.status === statusTab);
    }

    const q = runSearch.trim().toLowerCase();
    if (!q) return base;
    return base.filter(
      (r) =>
        r.request.toLowerCase().includes(q) ||
        formatWorkflow(r.workflow_id).toLowerCase().includes(q) ||
        (r.workflow_id || "").toLowerCase().includes(q),
    );
  }, [runs, reconciliationRuns, statusTab, runSearch]);

  const activeRun = filteredRuns.find((r) => r.id === routeRunId) || filteredRuns[0] || null;

  return (
    <div className="space-y-4">
      {/* Top toolbar: status tabs + refresh + prominent Create CTA */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs value={statusTab} onValueChange={(v) => setStatusTab(v as StatusTabId)}>
          <TabsList aria-label="Lọc trạng thái yêu cầu">
            {statusTabs.map((item) => (
              <TabsTrigger key={item.id} value={item.id}>
                {item.label}
                {typeof item.count === "number" && item.count > 0 && (
                  <span className="rounded-full bg-primary-soft px-1.5 text-xs font-semibold text-primary">
                    {item.count}
                  </span>
                )}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={refreshing}
            onClick={() => void handleRefreshRuns()}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
            <span className="hidden sm:inline">{refreshing ? "Đang tải…" : "Làm mới"}</span>
          </Button>
          <Button size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-4 w-4" /> Tạo yêu cầu mới
          </Button>
        </div>
      </div>

      <ErrorAlert error={error || queryError} />

      {/* Master-Detail Inbox */}
      {loadingRuns ? (
        <CardListSkeleton rows={4} />
      ) : runs.length === 0 && statusTab !== "reconciliation" ? (
        <EmptyState
          icon={<Workflow className="h-5 w-5" />}
          title="Chưa có yêu cầu nghiệp vụ nào"
          description="Khởi tạo yêu cầu mua sắm, hoàn ứng, nghỉ phép, cấp quyền hoặc hỗ trợ IT để hệ thống tự động phân tích chính sách và gửi phê duyệt."
          action={
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="h-4 w-4" /> Tạo yêu cầu đầu tiên
            </Button>
          }
        />
      ) : (
        <div className="grid items-start gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
          {/* Left inbox column */}
          <Card className="overflow-hidden">
            <div className="border-b border-border p-3">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  value={runSearch}
                  onChange={(e) => setRunSearch(e.target.value)}
                  placeholder="Tìm theo nội dung hoặc quy trình…"
                  className="h-8 pl-8 text-xs"
                />
              </div>
            </div>

            {filteredRuns.length === 0 ? (
              <div className="px-4 py-10 text-center text-xs text-muted-foreground">
                Không có yêu cầu phù hợp với bộ lọc hiện tại.
              </div>
            ) : (
              <div className="max-h-[calc(100vh-17rem)] divide-y divide-border overflow-y-auto">
                {filteredRuns.map((item) => {
                  const isSelected = activeRun?.id === item.id;
                  const WfIcon = (item.workflow_id && WORKFLOW_ICONS[item.workflow_id]) || Workflow;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => void navigate(`/requests/${item.id}`)}
                      className={cn(
                        "flex w-full cursor-pointer flex-col gap-1.5 p-3.5 text-left transition-colors",
                        isSelected
                          ? "border-l-2 border-l-primary bg-primary-soft/55"
                          : "hover:bg-muted/45",
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <Badge variant="outline">
                          <WfIcon className="h-3 w-3 text-primary" />
                          {formatWorkflow(item.workflow_id)}
                        </Badge>
                        <StatusBadge value={item.status} />
                      </div>
                      <p className="line-clamp-2 text-sm font-medium text-foreground">
                        {item.request}
                      </p>
                      {item.created_at && (
                        <span className="text-xs text-muted-foreground">
                          {new Date(item.created_at).toLocaleString("vi-VN")}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </Card>

          {/* Right detail pane */}
          <div className="min-w-0">
            {activeRun ? (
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
                onUploadAttachment={(file, kind) =>
                  void handleUploadAttachment(activeRun.id, file, kind)
                }
                canResubmit={statusTab !== "reconciliation"}
                resubmitting={resubmittingId === activeRun.id}
                onResubmit={(updatedRequest) => void handleResubmit(activeRun.id, updatedRequest)}
              />
            ) : (
              <EmptyState
                icon={<Workflow className="h-5 w-5" />}
                title="Chọn một yêu cầu để xem chi tiết"
                description="Mọi đề xuất, chính sách áp dụng, chứng từ đính kèm và tiến trình phê duyệt sẽ hiển thị tại đây."
              />
            )}
          </div>
        </div>
      )}

      {/* Create New Request Dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
          <DialogTitle>Tạo yêu cầu nghiệp vụ mới</DialogTitle>
          <DialogDescription>
            Chọn quy trình phù hợp hoặc nhập mô tả rồi bấm Gợi ý luồng để AI tự động định tuyến.
          </DialogDescription>

          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            <div className="space-y-2">
              <span className="text-xs font-medium text-muted-foreground">
                1. Chọn quy trình ({workflows.length})
              </span>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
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
                        "flex cursor-pointer items-start gap-2.5 rounded-xl border p-2.5 text-left transition-colors",
                        active
                          ? "border-primary bg-primary-soft/60 ring-1 ring-primary/20"
                          : "border-border bg-card hover:border-primary/40 hover:bg-muted/40",
                      )}
                    >
                      <span
                        className={cn(
                          "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg",
                          active
                            ? "bg-primary text-primary-foreground"
                            : "bg-muted text-muted-foreground",
                        )}
                      >
                        <Icon className="h-4 w-4" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <strong className="truncate text-xs font-semibold text-foreground">
                            {wf.title}
                          </strong>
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
                <div className="flex flex-wrap gap-1.5">
                  {catalog.map((item) => (
                    <button
                      key={item.sku}
                      type="button"
                      onClick={() => setRequest(`Mua 1 ${item.name} (${item.sku})`)}
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border bg-muted/35 px-2.5 py-1.5 text-xs transition-colors hover:border-primary/40 hover:bg-muted/70"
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
                  Tài liệu sẵn sàng ban hành (bấm để chọn nhanh)
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {readyDocs.slice(0, 6).map((doc) => (
                    <button
                      key={doc.id}
                      type="button"
                      onClick={() =>
                        setRequest(
                          `Ban hành tài liệu ${doc.title} cho phòng ${profile?.department || "ops"}`,
                        )
                      }
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border bg-muted/35 px-2.5 py-1.5 text-xs transition-colors hover:border-primary/40 hover:bg-muted/70"
                    >
                      <FileText className="h-3.5 w-3.5 text-primary" />
                      <span className="max-w-[200px] truncate font-medium text-foreground">
                        {doc.title}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {samplePrompts.length > 0 && (
              <div className="space-y-1.5">
                <span className="text-xs font-medium text-muted-foreground">Mẫu yêu cầu nhanh</span>
                <div className="flex flex-wrap gap-1.5">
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
                  2. Mô tả chi tiết yêu cầu
                </label>
                <span className="text-xs text-muted-foreground">Ctrl/Cmd + Enter để gửi</span>
              </div>
              <Textarea
                id="agent-request-input"
                rows={3}
                value={request}
                maxLength={2000}
                onChange={(e) => {
                  setRequest(e.target.value);
                  setRouteHint(null);
                }}
                onKeyDown={(e: KeyboardEvent<HTMLTextAreaElement>) => {
                  if (
                    (e.metaKey || e.ctrlKey) &&
                    e.key === "Enter" &&
                    !busy &&
                    selected &&
                    request.trim()
                  ) {
                    e.preventDefault();
                    void handleSubmit(e as unknown as FormEvent);
                  }
                }}
                placeholder={
                  activeWorkflow?.placeholder || "Nhập mô tả chi tiết yêu cầu nghiệp vụ của bạn…"
                }
                className="min-h-[88px]"
              />
              {routeHint && (
                <div className="space-y-1.5 rounded-xl border border-primary/25 bg-primary-soft/45 px-3.5 py-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-foreground">
                      Gợi ý:{" "}
                      <strong className="text-primary">
                        {workflows.find((w) => w.id === routeHint.workflow_id)?.title ||
                          formatWorkflow(routeHint.workflow_id)}
                      </strong>
                    </span>
                    <span className="font-mono font-semibold text-primary">
                      {Math.round(routeHint.confidence * 100)}%
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-background/80">
                    <div
                      className="h-full rounded-full bg-primary transition-[width] duration-300"
                      style={{ width: `${Math.round(routeHint.confidence * 100)}%` }}
                    />
                  </div>
                  <p className="text-muted-foreground">{routeHint.reason}</p>
                </div>
              )}
            </div>

            <ErrorAlert error={error} />

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
              {workflows.length > 1 ? (
                <Button
                  type="button"
                  variant="outline"
                  disabled={routing || !request.trim()}
                  onClick={() => void handleAutoRoute()}
                >
                  {routing ? <Spinner /> : <Sparkles className="h-4 w-4 text-primary" />}
                  Gợi ý luồng tự động
                </Button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-2">
                <Button variant="outline" onClick={() => setCreateOpen(false)}>
                  Hủy
                </Button>
                <Button type="submit" disabled={busy || !selected || !request.trim()}>
                  {busy && <Spinner />}
                  Gửi yêu cầu <ArrowRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

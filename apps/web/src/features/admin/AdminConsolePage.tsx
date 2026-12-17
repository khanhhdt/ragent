import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  BookOpen,
  Building2,
  CheckCircle2,
  MessageSquare,
  MessageSquarePlus,
  Palette,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  ThumbsUp,
  Users,
  Workflow,
} from "lucide-react";
import { api, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type {
  AdminAnalyticsResponse,
  Profile,
  WorkflowPolicyItem,
  WorkspaceSettings,
} from "@/lib/types";
import { cn, errorMessage, formatRelativeTime, formatWorkflow } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select, Textarea } from "@/components/ui/input";
import { CardListSkeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";

interface AdminConsolePageProps {
  profile: Profile;
  onProfileChange: (next: Profile) => void;
}

type AdminTab = "analytics" | "policies" | "branding";

const SUPPORT_KIND_LABELS: Record<string, string> = {
  bug: "Báo lỗi",
  suggestion: "Đề xuất",
  question: "Hỗ trợ",
};

export function AdminConsolePage({ profile, onProfileChange }: AdminConsolePageProps) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState<AdminTab>("analytics");

  // Analytics query
  const analyticsQuery = useQuery({
    queryKey: queryKeys.adminAnalytics,
    queryFn: () => api<AdminAnalyticsResponse>("/v1/admin/analytics"),
    refetchInterval: tab === "analytics" ? 30_000 : false,
  });

  // Policies query
  const policiesQuery = useQuery({
    queryKey: queryKeys.agentPolicies,
    queryFn: () => api<WorkflowPolicyItem[]>("/v1/agent/policies"),
    enabled: tab === "policies" && profile.features.agent,
  });

  // Workspace settings query
  const settingsQuery = useQuery({
    queryKey: queryKeys.adminSettings,
    queryFn: () => api<WorkspaceSettings>("/v1/admin/settings"),
    enabled: tab === "branding",
  });

  // Local editable drafts for policies & branding
  const [policyDrafts, setPolicyDrafts] = useState<Record<string, WorkflowPolicyItem>>({});
  const [savingWorkflowId, setSavingWorkflowId] = useState<string | null>(null);

  const [brandName, setBrandName] = useState(profile.workspace?.brand_name || "");
  const [brandTagline, setBrandTagline] = useState(profile.workspace?.brand_tagline || "");
  const [maintenanceNotice, setMaintenanceNotice] = useState(
    profile.workspace?.maintenance_notice || "",
  );
  const [settingsError, setSettingsError] = useState("");

  useEffect(() => {
    if (!policiesQuery.data) return;
    const map: Record<string, WorkflowPolicyItem> = {};
    for (const item of policiesQuery.data) {
      map[item.workflow_id] = item;
    }
    setPolicyDrafts(map);
  }, [policiesQuery.data]);

  useEffect(() => {
    if (!settingsQuery.data) return;
    setBrandName(settingsQuery.data.brand_name || "");
    setBrandTagline(settingsQuery.data.brand_tagline || "");
    setMaintenanceNotice(settingsQuery.data.maintenance_notice || "");
  }, [settingsQuery.data]);

  const supportStatusMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "open" | "in_progress" | "resolved" }) =>
      api(`/v1/admin/support/feedback/${id}`, json("PATCH", { status })),
    onSuccess: () => {
      toast.success("Đã cập nhật trạng thái phản hồi.");
      void queryClient.invalidateQueries({ queryKey: queryKeys.adminAnalytics });
    },
    onError: (err) => toast.error(`Không thể cập nhật: ${errorMessage(err)}`),
  });

  const saveSettingsMutation = useMutation({
    mutationFn: () =>
      api<WorkspaceSettings>(
        "/v1/admin/settings",
        json("PATCH", {
          brand_name: brandName.trim() || null,
          brand_tagline: brandTagline.trim() || null,
          maintenance_notice: maintenanceNotice.trim() || null,
        }),
      ),
    onSuccess: (updated) => {
      setSettingsError("");
      onProfileChange({
        ...profile,
        workspace: {
          name: updated.name,
          brand_name: updated.brand_name,
          brand_tagline: updated.brand_tagline,
          maintenance_notice: updated.maintenance_notice,
        },
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.adminSettings });
      toast.success("Đã lưu cấu hình thương hiệu và thông báo bảo trì.");
    },
    onError: (err) => setSettingsError(errorMessage(err)),
  });

  async function savePolicy(wfId: string) {
    const draft = policyDrafts[wfId];
    if (!draft) return;
    setSavingWorkflowId(wfId);
    try {
      await api(
        `/v1/agent/policies/${wfId}`,
        json("PUT", {
          enabled: draft.enabled,
          approval_ttl_seconds: draft.approval_ttl_seconds,
          auto_approve_max_cents: draft.auto_approve_max_cents,
          escalation_threshold_cents: draft.escalation_threshold_cents,
          escalation_threshold_vnd: draft.escalation_threshold_vnd,
          extended_leave_days: draft.extended_leave_days,
          max_jit_days: draft.max_jit_days,
          require_two_step_approval: draft.require_two_step_approval,
        }),
      );
      toast.success(`Đã lưu chính sách cho ${formatWorkflow(wfId)}.`);
      void queryClient.invalidateQueries({ queryKey: queryKeys.agentPolicies });
    } catch (err) {
      toast.error(`Lưu chính sách thất bại: ${errorMessage(err)}`);
    } finally {
      setSavingWorkflowId(null);
    }
  }

  function handleSaveBranding(e: FormEvent) {
    e.preventDefault();
    setSettingsError("");
    saveSettingsMutation.mutate();
  }

  const analytics = analyticsQuery.data;
  const maxDeptTotal = Math.max(
    1,
    ...(analytics?.by_department.map((d) => d.documents + d.runs + d.members) ?? [1]),
  );

  return (
    <div className="space-y-5">
      <Tabs value={tab} onValueChange={(v) => setTab(v as AdminTab)}>
        <TabsList aria-label="Bảng quản trị không gian làm việc">
          <TabsTrigger value="analytics">
            <BarChart3 className="h-3.5 w-3.5" />
            Phân tích &amp; Sức khỏe
          </TabsTrigger>
          {profile.features.agent && (
            <TabsTrigger value="policies">
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Chính sách quy trình
            </TabsTrigger>
          )}
          <TabsTrigger value="branding">
            <Palette className="h-3.5 w-3.5" />
            Thương hiệu &amp; Bảo trì
          </TabsTrigger>
        </TabsList>

        {/* Tab 1: Analytics & Health */}
        <TabsContent value="analytics" className="mt-5 space-y-5">
          <ErrorAlert error={analyticsQuery.error ? errorMessage(analyticsQuery.error) : ""} />

          {analyticsQuery.isLoading || !analytics ? (
            <CardListSkeleton rows={4} />
          ) : (
            <>
              {/* Service Health Strip */}
              <Card className="p-4">
                <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  <Activity className="h-3.5 w-3.5 text-primary" />
                  Trạng thái hạ tầng dịch vụ
                </div>
                <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                  {analytics.services_health.map((svc) => (
                    <div
                      key={svc.name}
                      className="flex items-start gap-2.5 rounded-xl border border-border/80 bg-muted/25 px-3 py-2.5"
                    >
                      <span
                        className={cn(
                          "mt-1 h-2.5 w-2.5 shrink-0 rounded-full",
                          svc.status === "ok"
                            ? "bg-success"
                            : svc.status === "warn"
                              ? "bg-warning"
                              : "bg-danger",
                        )}
                      />
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-foreground">{svc.name}</p>
                        <p className="truncate text-[11px] text-muted-foreground" title={svc.detail}>
                          {svc.detail}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>

              {/* KPI Grid */}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span>Thành viên hoạt động</span>
                    <Users className="h-4 w-4 text-primary" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums">
                    {analytics.kpis.active_members}
                    <span className="ml-1 text-sm font-normal text-muted-foreground">
                      / {analytics.kpis.total_members}
                    </span>
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Tài khoản đang kích hoạt trong tổ chức
                  </p>
                </Card>

                <Card className="p-4">
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span>Hỏi đáp (7 ngày / 30 ngày)</span>
                    <MessageSquare className="h-4 w-4 text-primary" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums">
                    {analytics.kpis.messages_7d}
                    <span className="ml-1 text-sm font-normal text-muted-foreground">
                      / {analytics.kpis.messages_30d}
                    </span>
                  </p>
                  <p className="mt-1 flex items-center gap-1 text-xs text-muted-foreground">
                    <ThumbsUp className="h-3 w-3 text-success" />
                    {analytics.kpis.satisfaction_pct !== null
                      ? `Hài lòng ${analytics.kpis.satisfaction_pct}% (${analytics.kpis.feedback_up}↑ / ${analytics.kpis.feedback_down}↓)`
                      : "Chưa có lượt đánh giá"}
                  </p>
                </Card>

                <Card className="p-4">
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span>Kho tài liệu sẵn sàng</span>
                    <BookOpen className="h-4 w-4 text-success" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums">
                    {analytics.kpis.ready_documents}
                    <span className="ml-1 text-sm font-normal text-muted-foreground">
                      / {analytics.kpis.total_documents}
                    </span>
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {analytics.kpis.failed_documents > 0 ? (
                      <span className="text-danger">
                        {analytics.kpis.failed_documents} tài liệu đang lỗi xử lý
                      </span>
                    ) : (
                      "Không có tài liệu lỗi"
                    )}
                  </p>
                </Card>

                <Card className="p-4">
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span>Quy trình nghiệp vụ</span>
                    <Workflow className="h-4 w-4 text-warning" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums">
                    {analytics.kpis.total_runs}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {analytics.kpis.succeeded_runs} hoàn tất · {analytics.kpis.pending_runs} chờ
                    duyệt
                  </p>
                </Card>
              </div>

              {/* Department & Workflow Breakdowns */}
              <div className="grid gap-5 lg:grid-cols-2">
                <Card className="p-5">
                  <div className="mb-4 flex items-center gap-2">
                    <Building2 className="h-4 w-4 text-primary" />
                    <h3 className="text-sm font-semibold">Mức độ sử dụng theo phòng ban</h3>
                  </div>
                  {analytics.by_department.length === 0 ? (
                    <p className="text-xs text-muted-foreground">Chưa có dữ liệu phòng ban.</p>
                  ) : (
                    <div className="space-y-3">
                      {analytics.by_department.map((dept) => {
                        const weight = Math.round(
                          ((dept.members + dept.documents + dept.runs) / maxDeptTotal) * 100,
                        );
                        return (
                          <div key={dept.department} className="space-y-1">
                            <div className="flex items-center justify-between text-xs">
                              <span className="font-medium text-foreground">{dept.department}</span>
                              <span className="text-muted-foreground">
                                {dept.members} nhân sự · {dept.documents} tài liệu · {dept.runs} yêu
                                cầu
                              </span>
                            </div>
                            <div className="h-2 overflow-hidden rounded-full bg-muted">
                              <div
                                className="h-full rounded-full bg-primary transition-all"
                                style={{ width: `${Math.max(8, weight)}%` }}
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </Card>

                <Card className="p-5">
                  <div className="mb-4 flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-primary" />
                    <h3 className="text-sm font-semibold">Thống kê theo quy trình nghiệp vụ</h3>
                  </div>
                  {analytics.by_workflow.length === 0 ? (
                    <p className="text-xs text-muted-foreground">Chưa có yêu cầu quy trình nào.</p>
                  ) : (
                    <div className="divide-y divide-border/70 text-xs">
                      {analytics.by_workflow.map((wf) => (
                        <div
                          key={wf.workflow_id}
                          className="flex items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0"
                        >
                          <span className="font-medium text-foreground">
                            {formatWorkflow(wf.workflow_id)}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <Badge variant="secondary">{wf.total} tổng</Badge>
                            <Badge variant="success">{wf.succeeded} xong</Badge>
                            {wf.pending > 0 && <Badge variant="warning">{wf.pending} chờ</Badge>}
                            {wf.failed > 0 && (
                              <Badge variant="destructive">{wf.failed} lỗi/từ chối</Badge>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </Card>
              </div>

              {/* Support Feedback Inbox */}
              <Card className="p-5">
                <div className="mb-4 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <MessageSquarePlus className="h-4 w-4 text-primary" />
                    <h3 className="text-sm font-semibold">Hộp thư Góp ý &amp; Báo lỗi nội bộ</h3>
                    {analytics.kpis.open_support_feedback > 0 && (
                      <Badge variant="warning">
                        {analytics.kpis.open_support_feedback} chưa xử lý
                      </Badge>
                    )}
                  </div>
                </div>

                {analytics.support_feedback.length === 0 ? (
                  <EmptyState
                    icon={<CheckCircle2 className="h-5 w-5" />}
                    title="Chưa có góp ý hay báo lỗi nào"
                    description="Phản hồi nhân viên gửi từ nút Trợ giúp (?) sẽ hiển thị tại đây."
                  />
                ) : (
                  <div className="space-y-2.5">
                    {analytics.support_feedback.map((item) => (
                      <div
                        key={item.id}
                        className="flex flex-col justify-between gap-3 rounded-xl border border-border/80 bg-muted/20 p-3.5 sm:flex-row sm:items-start"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant={item.kind === "bug" ? "destructive" : "default"}>
                              {SUPPORT_KIND_LABELS[item.kind] || item.kind}
                            </Badge>
                            <span className="text-xs font-semibold text-foreground">
                              {item.subject}
                            </span>
                            {item.page_path && (
                              <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                                {item.page_path}
                              </span>
                            )}
                          </div>
                          <p className="text-xs leading-relaxed text-muted-foreground">
                            {item.description}
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            Gửi bởi <strong className="text-foreground">{item.member_name}</strong>{" "}
                            · {formatRelativeTime(item.created_at)}
                          </p>
                        </div>

                        <div className="shrink-0">
                          <Select
                            aria-label={`Trạng thái phản hồi ${item.subject}`}
                            value={item.status}
                            disabled={supportStatusMutation.isPending}
                            onChange={(e) =>
                              supportStatusMutation.mutate({
                                id: item.id,
                                status: e.target.value as "open" | "in_progress" | "resolved",
                              })
                            }
                            className="h-8 w-36 text-xs"
                          >
                            <option value="open">Mới mở</option>
                            <option value="in_progress">Đang xử lý</option>
                            <option value="resolved">Đã giải quyết</option>
                          </Select>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
            </>
          )}
        </TabsContent>

        {/* Tab 2: Workflow Policies */}
        {profile.features.agent && (
          <TabsContent value="policies" className="mt-5 space-y-4">
            <ErrorAlert error={policiesQuery.error ? errorMessage(policiesQuery.error) : ""} />
            {policiesQuery.isLoading ? (
              <CardListSkeleton rows={4} />
            ) : (
              <div className="grid gap-4 lg:grid-cols-2">
                {Object.values(policyDrafts).map((policy) => (
                  <Card key={policy.workflow_id} className="space-y-4 p-5">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <h3 className="text-sm font-semibold text-foreground">
                          {formatWorkflow(policy.workflow_id)}
                        </h3>
                        <p className="font-mono text-[11px] text-muted-foreground">
                          {policy.workflow_id}
                        </p>
                      </div>
                      <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium">
                        <input
                          type="checkbox"
                          checked={policy.enabled}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [policy.workflow_id]: { ...policy, enabled: e.target.checked },
                            }))
                          }
                          className="h-4 w-4 rounded border-border accent-primary"
                        />
                        {policy.enabled ? "Đang bật" : "Đang tắt"}
                      </label>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="space-y-1">
                        <label className="text-[11px] font-medium text-muted-foreground">
                          Hạn SLA phê duyệt (giờ)
                        </label>
                        <Input
                          type="number"
                          min={1}
                          max={720}
                          value={Math.max(1, Math.round(policy.approval_ttl_seconds / 3600))}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [policy.workflow_id]: {
                                ...policy,
                                approval_ttl_seconds: Math.max(1, Number(e.target.value) || 1) * 3600,
                              },
                            }))
                          }
                        />
                      </div>

                      <div className="space-y-1">
                        <label className="text-[11px] font-medium text-muted-foreground">
                          Tự duyệt tối đa (USD)
                        </label>
                        <Input
                          type="number"
                          min={0}
                          value={Math.round(policy.auto_approve_max_cents / 100)}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [policy.workflow_id]: {
                                ...policy,
                                auto_approve_max_cents: Math.max(0, Number(e.target.value) || 0) * 100,
                              },
                            }))
                          }
                        />
                      </div>

                      <div className="space-y-1">
                        <label className="text-[11px] font-medium text-muted-foreground">
                          Ngưỡng chuyển cấp Admin (USD)
                        </label>
                        <Input
                          type="number"
                          min={0}
                          value={Math.round(policy.escalation_threshold_cents / 100)}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [policy.workflow_id]: {
                                ...policy,
                                escalation_threshold_cents:
                                  Math.max(0, Number(e.target.value) || 0) * 100,
                              },
                            }))
                          }
                        />
                      </div>

                      <div className="space-y-1">
                        <label className="text-[11px] font-medium text-muted-foreground">
                          Ngưỡng chuyển cấp (VNĐ)
                        </label>
                        <Input
                          type="number"
                          min={0}
                          step={500000}
                          value={policy.escalation_threshold_vnd ?? ""}
                          placeholder="Mặc định hệ thống"
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [policy.workflow_id]: {
                                ...policy,
                                escalation_threshold_vnd: e.target.value
                                  ? Math.max(0, Number(e.target.value))
                                  : null,
                              },
                            }))
                          }
                        />
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
                      <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-foreground">
                        <input
                          type="checkbox"
                          checked={policy.require_two_step_approval}
                          onChange={(e) =>
                            setPolicyDrafts((prev) => ({
                              ...prev,
                              [policy.workflow_id]: {
                                ...policy,
                                require_two_step_approval: e.target.checked,
                              },
                            }))
                          }
                          className="h-4 w-4 rounded border-border accent-primary"
                        />
                        Bắt buộc duyệt 2 cấp (Quản lý → Admin)
                      </label>

                      <Button
                        size="sm"
                        className="gap-1.5"
                        disabled={savingWorkflowId === policy.workflow_id}
                        onClick={() => void savePolicy(policy.workflow_id)}
                      >
                        {savingWorkflowId === policy.workflow_id ? (
                          <Spinner className="h-3.5 w-3.5" />
                        ) : (
                          <Save className="h-3.5 w-3.5" />
                        )}
                        Lưu chính sách
                      </Button>
                    </div>
                  </Card>
                ))}
              </div>
            )}
          </TabsContent>
        )}

        {/* Tab 3: Workspace Branding & Maintenance Notice */}
        <TabsContent value="branding" className="mt-5">
          <Card className="max-w-2xl p-6">
            <form onSubmit={handleSaveBranding} className="space-y-5">
              <div className="space-y-1">
                <h3 className="text-base font-semibold text-foreground">
                  Thương hiệu nội bộ &amp; Thông báo bảo trì
                </h3>
                <p className="text-xs text-muted-foreground">
                  Cập nhật tên hiển thị trên thanh bên và phát thông báo bảo trì toàn tổ chức theo
                  thời gian thực.
                </p>
              </div>

              <ErrorAlert error={settingsError} />

              <div className="space-y-1.5">
                <label htmlFor="ws-brand-name" className="block text-xs font-medium text-foreground">
                  Tên không gian làm việc
                </label>
                <Input
                  id="ws-brand-name"
                  maxLength={120}
                  value={brandName}
                  onChange={(e) => setBrandName(e.target.value)}
                  placeholder="Ví dụ: Ragent · Alpha Corp (để trống dùng mặc định Ragent)"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="ws-brand-tagline"
                  className="block text-xs font-medium text-foreground"
                >
                  Dòng mô tả ngắn dưới thương hiệu
                </label>
                <Input
                  id="ws-brand-tagline"
                  maxLength={200}
                  value={brandTagline}
                  onChange={(e) => setBrandTagline(e.target.value)}
                  placeholder="Ví dụ: Cổng tri thức nội bộ"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="ws-maintenance"
                  className="flex items-center gap-1.5 text-xs font-medium text-foreground"
                >
                  <AlertTriangle className="h-3.5 w-3.5 text-warning" />
                  Thông báo bảo trì toàn tổ chức (Banner)
                </label>
                <Textarea
                  id="ws-maintenance"
                  rows={3}
                  maxLength={300}
                  value={maintenanceNotice}
                  onChange={(e) => setMaintenanceNotice(e.target.value)}
                  placeholder="Để trống nếu hệ thống hoạt động bình thường. Ví dụ: Hệ thống sẽ bảo trì nâng cấp từ 22:00 đến 22:30 hôm nay."
                />
                <p className="text-[11px] text-muted-foreground">
                  Khi có nội dung, thanh thông báo sẽ xuất hiện ở đầu màn hình của mọi nhân viên
                  thuộc tổ chức.
                </p>
              </div>

              <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
                {maintenanceNotice && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setMaintenanceNotice("")}
                  >
                    Xóa thông báo bảo trì
                  </Button>
                )}
                <Button type="submit" className="gap-1.5" disabled={saveSettingsMutation.isPending}>
                  {saveSettingsMutation.isPending ? (
                    <Spinner className="h-3.5 w-3.5" />
                  ) : (
                    <Save className="h-4 w-4" />
                  )}
                  Lưu cài đặt
                </Button>
              </div>
            </form>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

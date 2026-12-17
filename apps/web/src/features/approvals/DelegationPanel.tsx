import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  Clock,
  Plus,
  ShieldAlert,
  Trash2,
  UserCheck,
} from "lucide-react";
import { api, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { ApprovalDelegationItem, Profile, TenantDirectory, WorkflowOption } from "@/lib/types";
import { errorMessage, formatDateTime, formatRole, formatWorkflow } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";

interface DelegationPanelProps {
  profile: Profile;
}

const PRESET_HOURS = [
  { label: "24 giờ", hours: 24 },
  { label: "3 ngày", hours: 72 },
  { label: "7 ngày", hours: 168 },
  { label: "14 ngày", hours: 336 },
] as const;

function toLocalInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function delegationState(item: ApprovalDelegationItem): {
  label: string;
  variant: "success" | "warning" | "secondary";
  isActiveOrScheduled: boolean;
} {
  if (!item.active) {
    return { label: "Đã thu hồi", variant: "secondary", isActiveOrScheduled: false };
  }
  const now = Date.now();
  const start = new Date(item.starts_at).getTime();
  const end = new Date(item.expires_at).getTime();
  if (end <= now) {
    return { label: "Đã hết hạn", variant: "secondary", isActiveOrScheduled: false };
  }
  if (start > now) {
    return { label: "Đã lên lịch", variant: "warning", isActiveOrScheduled: true };
  }
  return { label: "Đang hiệu lực", variant: "success", isActiveOrScheduled: true };
}

export function DelegationPanel({ profile }: DelegationPanelProps) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const canCreateDelegation = profile.role === "manager" || profile.role === "admin";

  const [delegateId, setDelegateId] = useState("");
  const [workflowId, setWorkflowId] = useState("");
  const [mode, setMode] = useState<"preset" | "custom">("preset");
  const [durationHours, setDurationHours] = useState<number>(72);
  const [startsAtLocal, setStartsAtLocal] = useState(() => toLocalInputValue(new Date()));
  const [expiresAtLocal, setExpiresAtLocal] = useState(() =>
    toLocalInputValue(new Date(Date.now() + 72 * 3600_000)),
  );
  const [formError, setFormError] = useState("");
  const [revokeTarget, setRevokeTarget] = useState<ApprovalDelegationItem | null>(null);

  const {
    data: delegations = [],
    isLoading,
    error: queryErr,
  } = useQuery({
    queryKey: queryKeys.agentDelegations,
    queryFn: () => api<ApprovalDelegationItem[]>("/v1/agent/delegations"),
  });

  const { data: directory } = useQuery({
    queryKey: queryKeys.directory,
    queryFn: () => api<TenantDirectory>("/v1/directory"),
    enabled: canCreateDelegation,
  });

  const { data: workflows = [] } = useQuery({
    queryKey: queryKeys.agentWorkflows,
    queryFn: () => api<WorkflowOption[]>("/v1/agent/workflows"),
    enabled: canCreateDelegation,
  });

  const eligibleColleagues = useMemo(
    () => (directory?.members ?? []).filter((m) => m.id !== profile.id),
    [directory, profile.id],
  );

  const createMutation = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<ApprovalDelegationItem>("/v1/agent/delegations", json("POST", body)),
    onSuccess: () => {
      toast.success("Đã tạo ủy quyền phê duyệt và gửi thông báo cho đồng nghiệp");
      setDelegateId("");
      setWorkflowId("");
      setFormError("");
      void queryClient.invalidateQueries({ queryKey: queryKeys.agentDelegations });
      void queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
    },
    onError: (err) => setFormError(errorMessage(err)),
  });

  const revokeMutation = useMutation({
    mutationFn: (id: string) => api(`/v1/agent/delegations/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Đã thu hồi ủy quyền phê duyệt");
      setRevokeTarget(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.agentDelegations });
      void queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary });
    },
    onError: (err) => toast.error(`Không thể thu hồi ủy quyền: ${errorMessage(err)}`),
  });

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setFormError("");
    if (!delegateId) {
      setFormError("Vui lòng chọn đồng nghiệp được ủy quyền.");
      return;
    }
    const payload: Record<string, unknown> = {
      delegate_id: delegateId,
      ...(workflowId ? { workflow_id: workflowId } : {}),
    };
    if (mode === "custom") {
      const start = new Date(startsAtLocal);
      const end = new Date(expiresAtLocal);
      if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
        setFormError("Thời gian bắt đầu hoặc kết thúc không hợp lệ.");
        return;
      }
      if (end <= start) {
        setFormError("Thời gian kết thúc phải sau thời gian bắt đầu.");
        return;
      }
      if (end.getTime() - start.getTime() > 30 * 24 * 3600_000) {
        setFormError("Thời hạn ủy quyền tối đa là 30 ngày.");
        return;
      }
      payload.starts_at = start.toISOString();
      payload.expires_at = end.toISOString();
    } else {
      payload.duration_hours = durationHours;
    }
    createMutation.mutate(payload);
  }

  const activeItems = delegations.filter((d) => delegationState(d).isActiveOrScheduled);
  const pastItems = delegations.filter((d) => !delegationState(d).isActiveOrScheduled);

  return (
    <div className="space-y-6">
      {queryErr && <ErrorAlert error={errorMessage(queryErr)} />}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,380px)_minmax(0,1fr)]">
        {/* Left: Create delegation card */}
        <Card className="h-fit space-y-4 p-5">
          <div className="flex items-start gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary-soft text-primary-soft-foreground">
              <CalendarClock className="h-4.5 w-4.5" />
            </span>
            <div>
              <h3 className="text-sm font-semibold text-foreground">
                Ủy quyền khi nghỉ phép / công tác
              </h3>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Tạm chuyển quyền phê duyệt cho đồng nghiệp trong khoảng thời gian vắng mặt để quy
                trình không bị gián đoạn.
              </p>
            </div>
          </div>

          {!canCreateDelegation ? (
            <div className="rounded-lg border border-border bg-muted/40 p-3.5 text-xs text-muted-foreground">
              <div className="flex items-center gap-2 font-medium text-foreground">
                <ShieldAlert className="h-4 w-4 text-warning" />
                Bạn đang có quyền duyệt do được ủy quyền
              </div>
              <p className="mt-1">
                Chỉ quản lý hoặc quản trị viên có quyền phê duyệt trực tiếp mới có thể tạo ủy quyền
                mới cho người khác.
              </p>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              {formError && <ErrorAlert error={formError} />}

              <div className="space-y-1.5">
                <label
                  htmlFor="delegate-member"
                  className="block text-xs font-medium text-foreground"
                >
                  Người nhận ủy quyền
                </label>
                <Select
                  id="delegate-member"
                  value={delegateId}
                  onChange={(e) => setDelegateId(e.target.value)}
                >
                  <option value="">— Chọn đồng nghiệp trong tổ chức —</option>
                  {eligibleColleagues.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name || m.subject} · {m.department} ({formatRole(m.role)})
                    </option>
                  ))}
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="delegate-workflow"
                  className="block text-xs font-medium text-foreground"
                >
                  Phạm vi quy trình
                </label>
                <Select
                  id="delegate-workflow"
                  value={workflowId}
                  onChange={(e) => setWorkflowId(e.target.value)}
                >
                  <option value="">Tất cả quy trình thuộc quyền của tôi</option>
                  {workflows.map((wf) => (
                    <option key={wf.id} value={wf.id}>
                      {formatWorkflow(wf.id)}
                    </option>
                  ))}
                </Select>
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-foreground">Thời hạn ủy quyền</span>
                  <div className="inline-flex rounded-lg border border-border bg-muted/50 p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setMode("preset")}
                      className={`cursor-pointer rounded-md px-2 py-0.5 font-medium transition-colors ${
                        mode === "preset"
                          ? "bg-card text-foreground shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      Nhanh
                    </button>
                    <button
                      type="button"
                      onClick={() => setMode("custom")}
                      className={`cursor-pointer rounded-md px-2 py-0.5 font-medium transition-colors ${
                        mode === "custom"
                          ? "bg-card text-foreground shadow-xs"
                          : "text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      Chọn lịch
                    </button>
                  </div>
                </div>

                {mode === "preset" ? (
                  <div className="grid grid-cols-4 gap-1.5">
                    {PRESET_HOURS.map((p) => (
                      <button
                        key={p.hours}
                        type="button"
                        onClick={() => setDurationHours(p.hours)}
                        className={`cursor-pointer rounded-lg border px-2 py-1.5 text-xs font-medium transition-colors ${
                          durationHours === p.hours
                            ? "border-primary bg-primary-soft text-primary-soft-foreground"
                            : "border-border bg-card text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                        }`}
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <div className="space-y-1">
                      <label htmlFor="del-start" className="text-[11px] text-muted-foreground">
                        Bắt đầu từ
                      </label>
                      <Input
                        id="del-start"
                        type="datetime-local"
                        value={startsAtLocal}
                        onChange={(e) => setStartsAtLocal(e.target.value)}
                      />
                    </div>
                    <div className="space-y-1">
                      <label htmlFor="del-end" className="text-[11px] text-muted-foreground">
                        Kết thúc lúc
                      </label>
                      <Input
                        id="del-end"
                        type="datetime-local"
                        value={expiresAtLocal}
                        onChange={(e) => setExpiresAtLocal(e.target.value)}
                      />
                    </div>
                  </div>
                )}
              </div>

              <Button
                type="submit"
                className="w-full gap-1.5"
                disabled={createMutation.isPending}
              >
                {createMutation.isPending ? (
                  <Spinner className="h-3.5 w-3.5" />
                ) : (
                  <Plus className="h-4 w-4" />
                )}
                Kích hoạt ủy quyền
              </Button>
            </form>
          )}
        </Card>

        {/* Right: Active & historical delegations */}
        <div className="space-y-5">
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-foreground">
                Ủy quyền đang hiệu lực &amp; đã lên lịch ({activeItems.length})
              </h3>
            </div>

            {isLoading ? (
              <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted-foreground">
                <Spinner /> Đang tải danh sách ủy quyền…
              </div>
            ) : activeItems.length === 0 ? (
              <EmptyState
                icon={<UserCheck className="h-5 w-5" />}
                title="Chưa có ủy quyền nào đang hiệu lực"
                description="Khi bạn ủy quyền cho đồng nghiệp hoặc nhận ủy quyền từ quản lý khác, thông tin sẽ hiển thị tại đây."
              />
            ) : (
              <div className="space-y-2.5">
                {activeItems.map((item) => {
                  const st = delegationState(item);
                  const isIncoming = item.delegate_id === profile.id;
                  const canRevoke =
                    item.delegator_id === profile.id || profile.role === "admin";
                  return (
                    <Card key={item.id} className="p-4">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={st.variant}>{st.label}</Badge>
                            {isIncoming && (
                              <Badge variant="default">Bạn nhận ủy quyền</Badge>
                            )}
                            <Badge variant="secondary">
                              {item.workflow_id
                                ? formatWorkflow(item.workflow_id)
                                : "Tất cả quy trình"}
                            </Badge>
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5 text-sm font-medium text-foreground">
                            <span>{item.delegator_name || "Quản lý"}</span>
                            <ArrowRight className="h-3.5 w-3.5 text-muted-foreground" />
                            <span className="text-primary">{item.delegate_name || "Đồng nghiệp"}</span>
                          </div>

                          <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            <Clock className="h-3.5 w-3.5 shrink-0" />
                            <span>
                              {formatDateTime(item.starts_at)} → {formatDateTime(item.expires_at)}
                            </span>
                          </p>
                        </div>

                        {canRevoke && (
                          <Button
                            variant="outline"
                            size="sm"
                            className="gap-1.5 text-danger hover:bg-danger/10 hover:text-danger"
                            onClick={() => setRevokeTarget(item)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Thu hồi
                          </Button>
                        )}
                      </div>
                    </Card>
                  );
                })}
              </div>
            )}
          </div>

          {pastItems.length > 0 && (
            <div className="space-y-2.5">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Lịch sử ủy quyền ({pastItems.length})
              </h4>
              <div className="space-y-2">
                {pastItems.slice(0, 8).map((item) => {
                  const st = delegationState(item);
                  return (
                    <div
                      key={item.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border/70 bg-muted/25 px-3.5 py-2.5 text-xs"
                    >
                      <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                        <span className="font-medium text-foreground">
                          {item.delegator_name || "Quản lý"} → {item.delegate_name || "Đồng nghiệp"}
                        </span>
                        <span>·</span>
                        <span>
                          {item.workflow_id ? formatWorkflow(item.workflow_id) : "Tất cả quy trình"}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] text-muted-foreground">
                          Hết hạn: {formatDateTime(item.expires_at)}
                        </span>
                        <Badge variant={st.variant}>{st.label}</Badge>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        onCancel={() => setRevokeTarget(null)}
        title="Thu hồi ủy quyền phê duyệt?"
        description={
          revokeTarget
            ? `${revokeTarget.delegate_name || "Đồng nghiệp"} sẽ không còn quyền phê duyệt thay cho ${revokeTarget.delegator_name || "bạn"} ngay lập tức.`
            : ""
        }
        confirmLabel="Thu hồi ngay"
        destructive
        busy={revokeMutation.isPending}
        onConfirm={() => {
          if (revokeTarget) revokeMutation.mutate(revokeTarget.id);
        }}
      />
    </div>
  );
}

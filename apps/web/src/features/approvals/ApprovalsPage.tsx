import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CalendarClock,
  Check,
  Clock,
  History,
  Keyboard,
  RotateCcw,
  ShieldCheck,
  UserRound,
  Workflow,
  X,
} from "lucide-react";
import { api, json } from "@/lib/api";
import { readJsonDraft, writeJsonDraft } from "@/lib/preferences";
import { queryKeys } from "@/lib/query";
import type { ApprovalDelegationItem, Profile, Run } from "@/lib/types";
import { cn, errorMessage, formatWorkflow } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Textarea } from "@/components/ui/input";
import { CardListSkeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { WORKFLOW_ICONS } from "@/features/agent/AgentPage";
import { RunDetailsCard } from "@/features/agent/RunDetailsCard";
import { DelegationPanel } from "./DelegationPanel";

type ApprovalTab = "pending" | "decided" | "delegations";

function formatSlaCountdown(expiresAt?: string): {
  label: string;
  variant: "secondary" | "warning" | "destructive";
} | null {
  if (!expiresAt) return null;
  const diffMs = new Date(expiresAt).getTime() - Date.now();
  if (Number.isNaN(diffMs)) return null;
  if (diffMs <= 0) {
    return { label: "Quá hạn duyệt", variant: "destructive" };
  }
  const totalMin = Math.floor(diffMs / 60_000);
  const hours = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  if (hours >= 24) {
    const days = Math.floor(hours / 24);
    return { label: `Còn ${days} ngày`, variant: "secondary" };
  }
  if (hours >= 4) {
    return { label: `Còn ${hours}g ${mins}p`, variant: "secondary" };
  }
  if (hours >= 1) {
    return { label: `Còn ${hours}g ${mins}p`, variant: "warning" };
  }
  return { label: `Còn ${Math.max(1, mins)} phút`, variant: "destructive" };
}

export function ApprovalsPage({ profile }: { profile: Profile }) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState<ApprovalTab>("pending");
  const [selectedId, setSelectedId] = useState<string>("");
  const [comments, setComments] = useState<Record<string, string>>(() =>
    readJsonDraft<Record<string, string>>("approval-comments", {}),
  );
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [nowTick, setNowTick] = useState(() => Date.now());
  const [confirmAction, setConfirmAction] = useState<{
    run: Run;
    decision: "reject" | "request_changes";
    reason: string;
  } | null>(null);

  // Refresh SLA countdown badges once a minute
  useEffect(() => {
    const timer = setInterval(() => setNowTick(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    writeJsonDraft("approval-comments", comments);
  }, [comments]);

  const approvalStatus = tab === "decided" ? "decided" : "pending";

  const { data: runs = [], isLoading: loading, error: queryErr } = useQuery({
    queryKey: queryKeys.approvals(approvalStatus),
    queryFn: () => api<Run[]>(`/v1/approvals?status=${approvalStatus}`),
    enabled: tab !== "delegations",
    refetchInterval: tab === "pending" ? 3000 : false,
  });

  const { data: pendingList = [] } = useQuery({
    queryKey: queryKeys.approvals("pending"),
    queryFn: () => api<Run[]>("/v1/approvals?status=pending"),
    enabled: tab !== "pending",
  });

  const { data: delegationsList = [] } = useQuery({
    queryKey: queryKeys.agentDelegations,
    queryFn: () => api<ApprovalDelegationItem[]>("/v1/agent/delegations"),
  });

  const activeDelegationsCount = useMemo(() => {
    const now = Date.now();
    return delegationsList.filter((d) => d.active && new Date(d.expires_at).getTime() > now).length;
  }, [delegationsList]);

  const pendingCount = tab === "pending" ? runs.length : pendingList.length;

  const activeRun = useMemo(
    () => runs.find((r) => r.id === selectedId) || runs[0] || null,
    [runs, selectedId],
  );

  async function decide(
    run: Run,
    decision: "approve" | "reject" | "request_changes",
    explicitComment?: string,
  ) {
    if (!run.approval) return;
    setBusyId(run.id);
    setError("");
    try {
      const comment = (explicitComment ?? comments[run.id])?.trim() || undefined;
      await api(
        `/v1/approvals/${run.approval.id}/decision`,
        json("POST", {
          decision,
          proposal_hash: run.approval.proposal_hash,
          ...(comment ? { comment } : {}),
        }),
      );
      setComments((prev) => {
        const next = { ...prev };
        delete next[run.id];
        return next;
      });
      setConfirmAction(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.approvals("pending") }),
        queryClient.invalidateQueries({ queryKey: queryKeys.approvals("decided") }),
        queryClient.invalidateQueries({ queryKey: queryKeys.agentRuns }),
        queryClient.invalidateQueries({ queryKey: queryKeys.homeSummary }),
        queryClient.invalidateQueries({ queryKey: queryKeys.notifications }),
        queryClient.invalidateQueries({ queryKey: queryKeys.backgroundJobs }),
      ]);
      toast.success(
        decision === "approve"
          ? "Đã phê duyệt yêu cầu."
          : decision === "request_changes"
            ? "Đã gửi yêu cầu bổ sung cho người tạo."
            : "Đã từ chối yêu cầu.",
      );
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusyId(null);
    }
  }

  function openConfirmDialog(run: Run, decision: "reject" | "request_changes") {
    setConfirmAction({
      run,
      decision,
      reason: comments[run.id] || "",
    });
  }

  // Keyboard shortcuts: J / K navigate queue, A approve, R reject
  useEffect(() => {
    if (confirmAction || tab === "delegations" || runs.length === 0) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        !target ||
        target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey
      ) {
        return;
      }
      const key = e.key.toLowerCase();
      const idx = runs.findIndex((r) => r.id === activeRun?.id);
      if (key === "j") {
        e.preventDefault();
        const next = runs[(idx + 1) % runs.length];
        if (next) setSelectedId(next.id);
      } else if (key === "k") {
        e.preventDefault();
        const prev = runs[(idx - 1 + runs.length) % runs.length];
        if (prev) setSelectedId(prev.id);
      } else if (
        tab === "pending" &&
        activeRun &&
        activeRun.status === "pending_approval" &&
        busyId !== activeRun.id
      ) {
        if (key === "a") {
          e.preventDefault();
          void decide(activeRun, "approve");
        } else if (key === "r") {
          e.preventDefault();
          openConfirmDialog(activeRun, "reject");
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [runs, activeRun, tab, busyId, confirmAction]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs
          value={tab}
          onValueChange={(v) => {
            setTab(v as ApprovalTab);
            setSelectedId("");
          }}
        >
          <TabsList aria-label="Danh sách phê duyệt">
            <TabsTrigger value="pending">
              <ShieldCheck className="h-3.5 w-3.5" />
              Chờ phê duyệt
              {pendingCount > 0 && (
                <Badge variant="warning" className="ml-0.5">
                  {pendingCount}
                </Badge>
              )}
            </TabsTrigger>
            <TabsTrigger value="decided">
              <History className="h-3.5 w-3.5" />
              Lịch sử đã xử lý
            </TabsTrigger>
            <TabsTrigger value="delegations">
              <CalendarClock className="h-3.5 w-3.5" />
              Ủy quyền
              {activeDelegationsCount > 0 && (
                <Badge variant="default" className="ml-0.5">
                  {activeDelegationsCount}
                </Badge>
              )}
            </TabsTrigger>
          </TabsList>
        </Tabs>

        {tab === "pending" && runs.length > 0 && (
          <div className="hidden items-center gap-2 text-xs text-muted-foreground md:inline-flex">
            <Keyboard className="h-3.5 w-3.5" />
            <span>
              <kbd className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-foreground">
                J
              </kbd>
              /
              <kbd className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-foreground">
                K
              </kbd>{" "}
              chuyển ·{" "}
              <kbd className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-foreground">
                A
              </kbd>{" "}
              duyệt ·{" "}
              <kbd className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-foreground">
                R
              </kbd>{" "}
              từ chối
            </span>
          </div>
        )}
      </div>

      {tab === "delegations" ? (
        <DelegationPanel profile={profile} />
      ) : (
        <>
          <ErrorAlert error={error || (queryErr ? errorMessage(queryErr) : "")} />

      {loading ? (
        <CardListSkeleton rows={3} />
      ) : runs.length === 0 ? (
        <EmptyState
          icon={
            tab === "pending" ? <ShieldCheck className="h-5 w-5" /> : <History className="h-5 w-5" />
          }
          title={tab === "pending" ? "Không có yêu cầu chờ duyệt" : "Chưa có lịch sử phê duyệt"}
          description={
            tab === "pending"
              ? "Khi nhân viên cùng phòng ban gửi đề xuất mua hàng, hoàn ứng, nghỉ phép hoặc cấp quyền, yêu cầu sẽ hiển thị tại đây."
              : "Các yêu cầu bạn đã phê duyệt hoặc từ chối sẽ được lưu lại tại đây để đối chiếu."
          }
        />
      ) : (
        <div
          className="grid items-start gap-4 lg:grid-cols-[340px_minmax(0,1fr)]"
          data-tick={nowTick}
        >
          {/* Left queue list */}
          <Card className="max-h-[calc(100vh-15rem)] divide-y divide-border overflow-y-auto">
            {runs.map((run) => {
              const isSelected = activeRun?.id === run.id;
              const WfIcon = (run.workflow_id && WORKFLOW_ICONS[run.workflow_id]) || Workflow;
              const sla =
                tab === "pending" ? formatSlaCountdown(run.approval?.expires_at) : null;

              return (
                <button
                  key={run.id}
                  type="button"
                  onClick={() => setSelectedId(run.id)}
                  className={cn(
                    "flex w-full cursor-pointer flex-col gap-1.5 p-3.5 text-left transition-colors",
                    isSelected
                      ? "border-l-2 border-l-primary bg-primary-soft/55"
                      : "hover:bg-muted/45",
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <Badge variant="outline">
                      <WfIcon className="h-3 w-3 text-primary" />
                      {formatWorkflow(run.workflow_id)}
                    </Badge>
                    {sla ? (
                      <Badge variant={sla.variant}>
                        <Clock className="h-3 w-3" /> {sla.label}
                      </Badge>
                    ) : (
                      <StatusBadge value={run.status} />
                    )}
                  </div>
                  <p className="line-clamp-2 text-sm font-medium text-foreground">{run.request}</p>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                    {run.requester && (
                      <span className="inline-flex items-center gap-1 truncate">
                        <UserRound className="h-3 w-3 shrink-0" />
                        <span className="truncate">{run.requester.display_name || "Nhân viên"}</span>
                      </span>
                    )}
                    {run.created_at && (
                      <span className="shrink-0">
                        {new Date(run.created_at).toLocaleDateString("vi-VN")}
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </Card>

          {/* Right active run detail + decision panel */}
          <div className="min-w-0">
            {activeRun && (
              <RunDetailsCard run={activeRun}>
                {tab === "pending" && activeRun.status === "pending_approval" ? (
                  <div className="space-y-3">
                    <Input
                      value={comments[activeRun.id] || ""}
                      maxLength={500}
                      onChange={(e) =>
                        setComments((prev) => ({
                          ...prev,
                          [activeRun.id]: e.target.value,
                        }))
                      }
                      placeholder="Ghi chú phê duyệt (tùy chọn khi duyệt; bắt buộc khi từ chối hoặc yêu cầu bổ sung)…"
                      className="h-9 text-xs"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          variant="outline"
                          disabled={busyId === activeRun.id}
                          onClick={() => openConfirmDialog(activeRun, "request_changes")}
                        >
                          <RotateCcw className="h-4 w-4" /> Yêu cầu bổ sung
                        </Button>
                        <Button
                          variant="outline"
                          className="border-danger/35 text-danger hover:bg-danger/10 hover:text-danger"
                          disabled={busyId === activeRun.id}
                          onClick={() => openConfirmDialog(activeRun, "reject")}
                        >
                          <X className="h-4 w-4" /> Từ chối
                        </Button>
                      </div>
                      <Button
                        size="lg"
                        disabled={busyId === activeRun.id}
                        onClick={() => void decide(activeRun, "approve")}
                      >
                        {busyId === activeRun.id ? <Spinner /> : <Check className="h-4 w-4" />}
                        Duyệt yêu cầu
                      </Button>
                    </div>
                  </div>
                ) : null}
              </RunDetailsCard>
            )}
          </div>
        </div>
      )}

      {/* Mandatory-reason confirm dialog for Reject / Request Changes */}
      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={
          confirmAction?.decision === "reject"
            ? "Xác nhận từ chối yêu cầu?"
            : "Yêu cầu bổ sung thông tin"
        }
        description={
          confirmAction?.decision === "reject"
            ? "Vui lòng nhập lý do từ chối để người tạo nắm rõ và lưu vào nhật ký kiểm toán."
            : "Mô tả rõ thông tin hoặc chứng từ cần bổ sung để người tạo cập nhật và gửi duyệt lại."
        }
        confirmLabel={
          confirmAction?.decision === "reject" ? "Xác nhận từ chối" : "Gửi yêu cầu bổ sung"
        }
        destructive={confirmAction?.decision === "reject"}
        busy={Boolean(confirmAction && busyId === confirmAction.run.id)}
        onCancel={() => setConfirmAction(null)}
        onConfirm={() => {
          if (!confirmAction) return;
          if (!confirmAction.reason.trim()) {
            toast.error("Vui lòng nhập lý do trước khi xác nhận.");
            return;
          }
          void decide(confirmAction.run, confirmAction.decision, confirmAction.reason);
        }}
      >
        {confirmAction && (
          <div className="space-y-1.5">
            <label htmlFor="approval-reason-input" className="block text-xs font-medium text-foreground">
              Lý do <span className="text-danger">*</span>
            </label>
            <Textarea
              id="approval-reason-input"
              autoFocus
              rows={3}
              maxLength={500}
              value={confirmAction.reason}
              onChange={(e) =>
                setConfirmAction((prev) => (prev ? { ...prev, reason: e.target.value } : null))
              }
              placeholder={
                confirmAction.decision === "reject"
                  ? "Ví dụ: Vượt ngân sách quý này hoặc chưa đủ căn cứ nghiệp vụ…"
                  : "Ví dụ: Vui lòng đính kèm hóa đơn VAT / báo giá chi tiết…"
              }
              className="text-sm"
            />
          </div>
        )}
      </ConfirmDialog>
        </>
      )}
    </div>
  );
}

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, History, RotateCcw, ShieldCheck, X } from "lucide-react";
import { api, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { Run } from "@/lib/types";
import { errorMessage } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { CardListSkeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { RunDetailsCard } from "@/features/agent/RunDetailsCard";

type ApprovalTab = "pending" | "decided";

export function ApprovalsPage() {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState<ApprovalTab>("pending");
  const [comments, setComments] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");

  const { data: runs = [], isLoading: loading, error: queryErr } = useQuery({
    queryKey: queryKeys.approvals(tab),
    queryFn: () => api<Run[]>(`/v1/approvals?status=${tab}`),
    refetchInterval: tab === "pending" ? 3000 : false,
  });

  const { data: pendingList = [] } = useQuery({
    queryKey: queryKeys.approvals("pending"),
    queryFn: () => api<Run[]>("/v1/approvals?status=pending"),
    enabled: tab === "decided",
  });

  const pendingCount = tab === "pending" ? runs.length : pendingList.length;

  async function decide(run: Run, decision: "approve" | "reject" | "request_changes") {
    if (!run.approval) return;
    setBusyId(run.id);
    setError("");
    try {
      const comment = comments[run.id]?.trim() || undefined;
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
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.approvals("pending") }),
        queryClient.invalidateQueries({ queryKey: queryKeys.approvals("decided") }),
        queryClient.invalidateQueries({ queryKey: queryKeys.agentRuns }),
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

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Tabs value={tab} onValueChange={(v) => setTab(v as ApprovalTab)}>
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
          </TabsList>
        </Tabs>
      </div>

      <ErrorAlert error={error || (queryErr ? errorMessage(queryErr) : "")} />

      {loading ? (
        <CardListSkeleton rows={3} />
      ) : runs.length === 0 ? (
        <EmptyState
          icon={tab === "pending" ? <ShieldCheck className="h-5 w-5" /> : <History className="h-5 w-5" />}
          title={tab === "pending" ? "Không có yêu cầu chờ duyệt" : "Chưa có lịch sử phê duyệt"}
          description={
            tab === "pending"
              ? "Khi nhân viên cùng phòng ban gửi đề xuất mua hàng hoặc ticket IT, yêu cầu sẽ hiển thị tại đây."
              : "Các yêu cầu bạn đã phê duyệt hoặc từ chối sẽ được lưu lại tại đây để đối chiếu."
          }
        />
      ) : (
        <div className="space-y-4">
          {runs.map((run) => (
            <RunDetailsCard key={run.id} run={run}>
              {tab === "pending" && run.status === "pending_approval" ? (
                <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <Input
                    value={comments[run.id] || ""}
                    maxLength={500}
                    onChange={(e) =>
                      setComments((prev) => ({
                        ...prev,
                        [run.id]: e.target.value,
                      }))
                    }
                    placeholder="Ghi chú / lý do duyệt hoặc từ chối (tùy chọn)…"
                    className="h-9 flex-1 text-xs"
                  />
                  <div className="flex flex-wrap items-center justify-end gap-2">
                    <Button
                      variant="outline"
                      disabled={busyId === run.id}
                      onClick={() => void decide(run, "request_changes")}
                    >
                      <RotateCcw className="h-4 w-4" /> Yêu cầu bổ sung
                    </Button>
                    <Button
                      variant="outline"
                      disabled={busyId === run.id}
                      onClick={() => void decide(run, "reject")}
                    >
                      <X className="h-4 w-4" /> Từ chối
                    </Button>
                    <Button disabled={busyId === run.id} onClick={() => void decide(run, "approve")}>
                      {busyId === run.id ? <Spinner /> : <Check className="h-4 w-4" />}
                      Duyệt yêu cầu
                    </Button>
                  </div>
                </div>
              ) : null}
            </RunDetailsCard>
          ))}
        </div>
      )}
    </div>
  );
}

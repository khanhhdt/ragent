import { useCallback, useEffect, useState } from "react";
import { Check, History, RotateCcw, ShieldCheck, X } from "lucide-react";
import { api, json } from "@/lib/api";
import type { Run } from "@/lib/types";
import { cn, errorMessage } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { RunDetailsCard } from "@/features/agent/RunDetailsCard";

type ApprovalTab = "pending" | "decided";

export function ApprovalsPage({ onCountChange }: { onCountChange?: (count: number) => void }) {
  const [tab, setTab] = useState<ApprovalTab>("pending");
  const [runs, setRuns] = useState<Run[]>([]);
  const [comments, setComments] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const toast = useToast();

  const load = useCallback(
    async (targetTab: ApprovalTab = tab) => {
      const items = await api<Run[]>(`/v1/approvals?status=${targetTab}`);
      setRuns(items);
      if (targetTab === "pending") {
        onCountChange?.(items.length);
      } else {
        const pending = await api<Run[]>("/v1/approvals?status=pending").catch(() => null);
        if (pending) onCountChange?.(pending.length);
      }
      setLoading(false);
    },
    [tab, onCountChange],
  );

  useEffect(() => {
    setLoading(true);
    const update = () => {
      if (document.visibilityState === "visible") {
        void load(tab).catch((e) => {
          setError(errorMessage(e));
          setLoading(false);
        });
      }
    };
    void load(tab).catch((e) => {
      setError(errorMessage(e));
      setLoading(false);
    });
    const timer = setInterval(update, 3000);
    document.addEventListener("visibilitychange", update);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", update);
    };
  }, [tab, load]);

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
      await load(tab);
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
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setTab("pending")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
              tab === "pending"
                ? "bg-primary text-primary-foreground"
                : "bg-muted text-muted-foreground hover:text-foreground",
            )}
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            Chờ phê duyệt
            {tab === "pending" && (
              <Badge variant={runs.length > 0 ? "warning" : "secondary"} className="ml-0.5">
                {runs.length}
              </Badge>
            )}
          </button>
          <button
            type="button"
            onClick={() => setTab("decided")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
              tab === "decided"
                ? "bg-primary text-primary-foreground"
                : "bg-muted text-muted-foreground hover:text-foreground",
            )}
          >
            <History className="h-3.5 w-3.5" />
            Lịch sử đã xử lý
          </button>
        </div>
      </div>

      <ErrorAlert error={error} />

      {loading ? (
        <div className="flex items-center justify-center gap-2 py-14 text-sm text-muted-foreground">
          <Spinner /> Đang tải danh sách phê duyệt…
        </div>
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
                    <Button
                      disabled={busyId === run.id}
                      onClick={() => void decide(run, "approve")}
                    >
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

import { useEffect, useState } from "react";
import { Check, ShieldCheck, X } from "lucide-react";
import { api, json } from "@/lib/api";
import type { Run } from "@/lib/types";
import { errorMessage } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";
import { RunDetailsCard } from "@/features/agent/RunDetailsCard";

export function ApprovalsPage({ onCountChange }: { onCountChange?: (count: number) => void }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const toast = useToast();

  const load = async () => {
    const items = await api<Run[]>("/v1/approvals");
    setRuns(items);
    onCountChange?.(items.length);
    setLoading(false);
  };

  useEffect(() => {
    const update = () => {
      if (document.visibilityState === "visible") {
        void load().catch((e) => {
          setError(errorMessage(e));
          setLoading(false);
        });
      }
    };
    void load().catch((e) => {
      setError(errorMessage(e));
      setLoading(false);
    });
    const timer = setInterval(update, 3000);
    document.addEventListener("visibilitychange", update);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);

  async function decide(run: Run, decision: "approve" | "reject") {
    if (!run.approval) return;
    setBusyId(run.id);
    setError("");
    try {
      await api(
        `/v1/approvals/${run.approval.id}/decision`,
        json("POST", { decision, proposal_hash: run.approval.proposal_hash }),
      );
      await load();
      toast.success(decision === "approve" ? "Đã phê duyệt yêu cầu." : "Đã từ chối yêu cầu.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-semibold">Hàng đợi chờ phê duyệt</h2>
          <Badge variant={runs.length > 0 ? "warning" : "secondary"}>{runs.length}</Badge>
        </div>
      </div>

      <ErrorAlert error={error} />

      {loading ? (
        <div className="flex items-center justify-center gap-2 py-14 text-sm text-muted-foreground">
          <Spinner /> Đang tải danh sách phê duyệt…
        </div>
      ) : runs.length === 0 ? (
        <EmptyState
          icon={<ShieldCheck className="h-5 w-5" />}
          title="Không có yêu cầu chờ duyệt"
          description="Khi nhân viên cùng phòng ban gửi đề xuất mua hàng hoặc ticket IT, yêu cầu sẽ hiển thị tại đây."
        />
      ) : (
        <div className="space-y-4">
          {runs.map((run) => (
            <RunDetailsCard key={run.id} run={run}>
              <div className="flex flex-wrap items-center justify-end gap-2">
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
            </RunDetailsCard>
          ))}
        </div>
      )}
    </div>
  );
}

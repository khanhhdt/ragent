import type { ReactNode } from "react";
import { ArrowUpRight, Clock, FileText, Receipt } from "lucide-react";
import { openSource } from "@/lib/api";
import type { Run } from "@/lib/types";
import { errorMessage, formatCurrency } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";

export function RunDetailsCard({ run, children }: { run: Run; children?: ReactNode }) {
  const proposal = run.proposal;
  const toast = useToast();

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border bg-muted/30 px-5 py-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {run.workflow_id && (
              <Badge variant="outline">
                {run.workflow_id}
                {run.workflow_version ? ` · v${run.workflow_version}` : ""}
              </Badge>
            )}
            <StatusBadge value={run.status} />
          </div>
          <h3 className="text-sm font-semibold leading-snug">{run.request}</h3>
        </div>
        {run.approval?.expires_at && run.status === "pending_approval" && (
          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            <Clock className="h-3.5 w-3.5" />
            Hạn duyệt: {new Date(run.approval.expires_at).toLocaleString("vi-VN")}
          </span>
        )}
      </div>

      <div className="space-y-4 p-5">
        {proposal && "sku" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-3">
            <div>
              <dt className="text-xs text-muted-foreground">Mã sản phẩm (SKU)</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.sku}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Số lượng</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.quantity}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Tổng dự kiến</dt>
              <dd className="mt-0.5 text-sm font-semibold text-primary">
                {formatCurrency(
                  proposal.inventory.unit_price_cents * proposal.quantity,
                  proposal.inventory.currency,
                )}
              </dd>
            </div>
          </dl>
        )}

        {proposal && "summary" in proposal && (
          <div className="rounded-lg border border-border bg-muted/35 p-3.5">
            <p className="text-xs font-medium text-muted-foreground">Tóm tắt yêu cầu</p>
            <p className="mt-1 text-sm">{proposal.summary}</p>
          </div>
        )}

        {run.knowledge && run.knowledge.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Tài liệu tri thức đã tham chiếu
            </p>
            <div className="grid gap-2 sm:grid-cols-2">
              {run.knowledge.map((item) => (
                <button
                  type="button"
                  key={item.url}
                  onClick={() =>
                    void openSource(item.url, item.title, null).catch((err) =>
                      toast.error(errorMessage(err)),
                    )
                  }
                  className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border bg-muted/30 px-3 py-2 text-left text-xs font-medium transition-colors hover:border-primary/40 hover:bg-muted/60"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <FileText className="h-4 w-4 shrink-0 text-primary" />
                    <span className="truncate">{item.title}</span>
                  </span>
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                </button>
              ))}
            </div>
          </div>
        )}

        {(run.result?.order_id || run.result?.ticket_id || run.result?.code || run.result?.error) && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/40 px-3.5 py-2.5 text-xs">
            <Receipt className="h-4 w-4 text-primary" />
            {run.result.order_id && (
              <span>
                Mã đơn sandbox: <code className="rounded bg-background px-1.5 py-0.5 font-mono">{run.result.order_id}</code>
              </span>
            )}
            {run.result.ticket_id && (
              <span>
                Mã ticket sandbox: <code className="rounded bg-background px-1.5 py-0.5 font-mono">{run.result.ticket_id}</code>
              </span>
            )}
            {run.result.code && (
              <span>
                Mã kết quả: <code className="rounded bg-background px-1.5 py-0.5 font-mono">{run.result.code}</code>
              </span>
            )}
            {run.result.error && (
              <span className="text-red-600 dark:text-red-400">
                Lý do: <code className="rounded bg-background px-1.5 py-0.5 font-mono">{run.result.error}</code>
              </span>
            )}
          </div>
        )}

        {children && <div className="border-t border-border pt-4">{children}</div>}
      </div>
    </Card>
  );
}

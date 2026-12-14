import type { ReactNode } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Ban,
  Clock,
  FileText,
  History,
  MessageSquareText,
  Receipt,
  RefreshCcw,
  ShieldAlert,
  Sparkles,
  UserRound,
} from "lucide-react";
import { openSource } from "@/lib/api";
import type { Run } from "@/lib/types";
import {
  auditActionLabels,
  errorMessage,
  formatAgentError,
  formatCurrency,
  policyReasonLabels,
  ticketCategoryLabels,
  ticketPriorityLabels,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Spinner } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";

const priorityVariants: Record<string, "secondary" | "info" | "warning" | "destructive"> = {
  low: "secondary",
  medium: "info",
  high: "warning",
  urgent: "destructive",
};

export function RunDetailsCard({
  run,
  children,
  canCancel = false,
  cancelling = false,
  onCancel,
  canReconcile = false,
  reconciling = false,
  onReconcile,
}: {
  run: Run;
  children?: ReactNode;
  canCancel?: boolean;
  cancelling?: boolean;
  onCancel?: () => void;
  canReconcile?: boolean;
  reconciling?: boolean;
  onReconcile?: () => void;
}) {
  const proposal = run.proposal;
  const analysis = run.analysis;
  const toast = useToast();

  const showCancel = canCancel && onCancel && (run.status === "queued" || run.status === "pending_approval");
  const showReconcile = canReconcile && onReconcile && run.status === "needs_reconciliation";
  const hasErrorResult = Boolean(run.result?.code || run.result?.error || run.result?.detail);

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border bg-muted/30 px-5 py-4">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            {run.workflow_id && (
              <Badge variant="outline">
                {run.workflow_id}
                {run.workflow_version ? ` · v${run.workflow_version}` : ""}
              </Badge>
            )}
            <StatusBadge value={run.status} />
            {analysis?.category && (
              <Badge variant="secondary">
                {ticketCategoryLabels[analysis.category] || analysis.category}
              </Badge>
            )}
            {analysis?.priority && (
              <Badge variant={priorityVariants[analysis.priority] || "secondary"}>
                Ưu tiên: {ticketPriorityLabels[analysis.priority] || analysis.priority}
              </Badge>
            )}
          </div>
          <h3 className="text-sm font-semibold leading-snug">{run.request}</h3>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {run.requester && (
              <span className="inline-flex items-center gap-1">
                <UserRound className="h-3.5 w-3.5" />
                {run.requester.display_name || "Nhân viên"} · {run.requester.department}
              </span>
            )}
            {run.created_at && (
              <span className="inline-flex items-center gap-1">
                <Clock className="h-3.5 w-3.5" />
                Tạo lúc: {new Date(run.created_at).toLocaleString("vi-VN")}
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-col items-end gap-2">
          {run.approval?.expires_at && run.status === "pending_approval" && (
            <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
              <Clock className="h-3.5 w-3.5" />
              Hạn duyệt: {new Date(run.approval.expires_at).toLocaleString("vi-VN")}
            </span>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {showCancel && (
              <Button variant="outline" size="sm" disabled={cancelling} onClick={onCancel}>
                {cancelling ? <Spinner /> : <Ban className="h-3.5 w-3.5" />}
                Hủy yêu cầu
              </Button>
            )}
            {showReconcile && (
              <Button variant="default" size="sm" disabled={reconciling} onClick={onReconcile}>
                {reconciling ? <Spinner /> : <RefreshCcw className="h-3.5 w-3.5" />}
                Đối soát lại
              </Button>
            )}
          </div>
        </div>
      </div>

      <div className="space-y-4 p-5">
        {proposal && "sku" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-muted-foreground">Mã sản phẩm (SKU)</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.sku}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Số lượng / Tồn kho</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {proposal.quantity}
                {typeof proposal.inventory.on_hand === "number" && (
                  <span className="ml-1 text-xs font-normal text-muted-foreground">
                    (còn {proposal.inventory.on_hand})
                  </span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Đơn giá</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {formatCurrency(proposal.inventory.unit_price_cents, proposal.inventory.currency)}
              </dd>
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

        {analysis?.policy && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/25 px-3.5 py-2.5 text-xs">
            <ShieldAlert className="h-4 w-4 shrink-0 text-primary" />
            <span className="font-medium text-foreground">
              Chính sách duyệt: {policyReasonLabels[analysis.policy.reason] || analysis.policy.reason}
            </span>
            {analysis.policy.require_approval && (
              <Badge variant="outline" className="text-[11px]">
                Cấp duyệt: {analysis.policy.approver_role}
              </Badge>
            )}
          </div>
        )}

        {analysis?.suggested_steps && analysis.suggested_steps.length > 0 && (
          <div className="space-y-2.5 rounded-lg border border-primary/20 bg-primary/5 p-3.5">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
              <Sparkles className="h-3.5 w-3.5" />
              Gợi ý tự xử lý từ tài liệu IT nội bộ
            </div>
            <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed text-foreground">
              {analysis.suggested_steps.map((step, index) => (
                <li key={index}>{step}</li>
              ))}
            </ul>
            {analysis.grounded_hints && analysis.grounded_hints.length > 0 && (
              <div className="space-y-1.5 border-t border-primary/15 pt-2">
                {analysis.grounded_hints.map((hint, idx) => (
                  <button
                    key={`${hint.url}-${idx}`}
                    type="button"
                    onClick={() =>
                      void openSource(hint.url, hint.title, hint.page).catch((err) =>
                        toast.error(errorMessage(err)),
                      )
                    }
                    className="flex w-full cursor-pointer items-start justify-between gap-2 rounded-md bg-background/70 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-background"
                  >
                    <span className="min-w-0">
                      <span className="font-medium text-foreground">{hint.title}</span>
                      {hint.page ? <span className="text-muted-foreground"> · Trang {hint.page}</span> : null}
                      <span className="mt-0.5 block line-clamp-2 text-muted-foreground">“{hint.quote}”</span>
                    </span>
                    <ArrowUpRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {analysis?.policy_references && analysis.policy_references.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Chính sách mua sắm liên quan (RAG)
            </p>
            <div className="space-y-1.5">
              {analysis.policy_references.map((ref, idx) => (
                <button
                  key={`${ref.url}-${idx}`}
                  type="button"
                  onClick={() =>
                    void openSource(ref.url, ref.title, ref.page).catch((err) =>
                      toast.error(errorMessage(err)),
                    )
                  }
                  className="flex w-full cursor-pointer items-start justify-between gap-2 rounded-lg border border-border bg-muted/30 px-3 py-2 text-left text-xs transition-colors hover:border-primary/40 hover:bg-muted/60"
                >
                  <span className="min-w-0">
                    <span className="font-medium text-foreground">{ref.title}</span>
                    {ref.page ? <span className="text-muted-foreground"> · Trang {ref.page}</span> : null}
                    <span className="mt-0.5 block line-clamp-2 text-muted-foreground">{ref.excerpt}</span>
                  </span>
                  <ArrowUpRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                </button>
              ))}
            </div>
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

        {run.approval?.decision && (
          <div className="space-y-1 rounded-lg border border-border bg-muted/30 px-3.5 py-2.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium">
                <MessageSquareText className="h-3.5 w-3.5 text-primary" />
                {run.approval.decision === "approve" ? "Đã phê duyệt" : "Đã từ chối"}
                {run.approval.decided_by_name ? ` bởi ${run.approval.decided_by_name}` : ""}
              </span>
              {run.approval.decided_at && (
                <span className="text-muted-foreground">
                  {new Date(run.approval.decided_at).toLocaleString("vi-VN")}
                </span>
              )}
            </div>
            {run.approval.comment && (
              <p className="text-muted-foreground">Ghi chú: {run.approval.comment}</p>
            )}
          </div>
        )}

        {(run.result?.order_id || run.result?.ticket_id) && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3.5 py-2.5 text-xs">
            <Receipt className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            {run.result.order_id && (
              <span>
                Mã đơn sandbox:{" "}
                <code className="rounded bg-background px-1.5 py-0.5 font-mono">{run.result.order_id}</code>
              </span>
            )}
            {run.result.ticket_id && (
              <span>
                Mã ticket sandbox:{" "}
                <code className="rounded bg-background px-1.5 py-0.5 font-mono">{run.result.ticket_id}</code>
              </span>
            )}
          </div>
        )}

        {hasErrorResult && !run.result?.order_id && !run.result?.ticket_id && (
          <div className="flex items-start gap-2 rounded-lg border border-red-500/25 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-700 dark:text-red-300">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-0.5">
              <p className="font-medium">
                {formatAgentError(run.result?.code || run.result?.error, run.result?.detail)}
              </p>
              {run.result?.code && (
                <p className="text-[11px] opacity-80">
                  Mã hệ thống: <code className="font-mono">{run.result.code}</code>
                </p>
              )}
            </div>
          </div>
        )}

        {run.audit_events && run.audit_events.length > 0 && (
          <details className="rounded-lg border border-border bg-muted/20 px-3.5 py-2.5 text-xs">
            <summary className="flex cursor-pointer items-center gap-1.5 font-medium text-muted-foreground hover:text-foreground">
              <History className="h-3.5 w-3.5" />
              Nhật ký xử lý ({run.audit_events.length} sự kiện)
            </summary>
            <ol className="mt-2.5 space-y-1.5 border-l border-border pl-3">
              {run.audit_events.map((event, idx) => (
                <li key={`${event.action}-${idx}`} className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="text-foreground">
                    {auditActionLabels[event.action] || event.action}
                    {event.actor_name ? (
                      <span className="text-muted-foreground"> · {event.actor_name}</span>
                    ) : null}
                  </span>
                  <span className="text-[11px] text-muted-foreground">
                    {new Date(event.created_at).toLocaleString("vi-VN")}
                  </span>
                </li>
              ))}
            </ol>
          </details>
        )}

        {children && <div className="border-t border-border pt-4">{children}</div>}
      </div>
    </Card>
  );
}

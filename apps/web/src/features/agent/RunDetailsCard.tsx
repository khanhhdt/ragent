import { useEffect, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Ban,
  Clock,
  FileText,
  History,
  MessageSquareText,
  Paperclip,
  Receipt,
  RefreshCcw,
  Send,
  ShieldAlert,
  Sparkles,
  Upload,
  UserRound,
} from "lucide-react";
import { openSource } from "@/lib/api";
import type { AttachmentItem, Run } from "@/lib/types";
import {
  accessLevelLabels,
  auditActionLabels,
  errorMessage,
  expenseCategoryLabels,
  formatAgentError,
  formatCurrency,
  formatMoney,
  formatRole,
  formatWorkflow,
  leaveTypeLabels,
  policyReasonLabels,
  riskLevelLabels,
  ticketCategoryLabels,
  ticketPriorityLabels,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";

const ATTACHMENT_KIND_LABELS: Record<string, string> = {
  receipt: "Hóa đơn / Chứng từ",
  nda: "Thỏa thuận NDA",
  quote: "Báo giá",
  medical_note: "Giấy khám bệnh",
  supporting: "Tài liệu bổ sung",
};

const priorityVariants: Record<string, "secondary" | "info" | "warning" | "destructive"> = {
  low: "secondary",
  medium: "info",
  high: "warning",
  urgent: "destructive",
};

const RECEIPT_FIELDS: { key: keyof NonNullable<Run["result"]>; label: string }[] = [
  { key: "order_id", label: "Mã đơn hàng" },
  { key: "ticket_id", label: "Mã ticket IT" },
  { key: "expense_id", label: "Mã phiếu hoàn ứng" },
  { key: "leave_id", label: "Mã đơn nghỉ phép" },
  { key: "grant_id", label: "Mã cấp quyền JIT" },
  { key: "publish_id", label: "Mã công bố tài liệu" },
  { key: "onboarding_id", label: "Mã gói onboarding" },
  { key: "contract_id", label: "Mã hồ sơ hợp đồng" },
];

export function RunDetailsCard({
  run,
  children,
  canCancel = false,
  cancelling = false,
  onCancel,
  canReconcile = false,
  reconciling = false,
  onReconcile,
  canUploadAttachment = false,
  uploadingAttachment = false,
  onUploadAttachment,
  canResubmit = false,
  resubmitting = false,
  onResubmit,
}: {
  run: Run;
  children?: ReactNode;
  canCancel?: boolean;
  cancelling?: boolean;
  onCancel?: () => void;
  canReconcile?: boolean;
  reconciling?: boolean;
  onReconcile?: () => void;
  canUploadAttachment?: boolean;
  uploadingAttachment?: boolean;
  onUploadAttachment?: (file: File, kind: AttachmentItem["kind"]) => void;
  canResubmit?: boolean;
  resubmitting?: boolean;
  onResubmit?: (updatedRequest: string) => void;
}) {
  const proposal = run.proposal;
  const analysis = run.analysis;
  const toast = useToast();
  const [attachmentKind, setAttachmentKind] = useState<AttachmentItem["kind"]>(
    run.workflow_id === "expense-claim"
      ? "receipt"
      : run.workflow_id === "vendor-contract"
        ? "nda"
        : "supporting",
  );
  const [resubmitText, setResubmitText] = useState(run.request);

  useEffect(() => {
    setResubmitText(run.request);
    setAttachmentKind(
      run.workflow_id === "expense-claim"
        ? "receipt"
        : run.workflow_id === "vendor-contract"
          ? "nda"
          : "supporting",
    );
  }, [run.id, run.request, run.workflow_id]);

  const showCancel =
    canCancel &&
    onCancel &&
    (run.status === "queued" || run.status === "pending_approval" || run.status === "changes_requested");
  const showReconcile = canReconcile && onReconcile && run.status === "needs_reconciliation";
  const showUpload =
    canUploadAttachment &&
    onUploadAttachment &&
    (run.status === "queued" || run.status === "pending_approval" || run.status === "changes_requested");
  const showResubmit = canResubmit && onResubmit && run.status === "changes_requested";
  const receipts = RECEIPT_FIELDS.filter(({ key }) => Boolean(run.result?.[key]));
  const hasErrorResult = Boolean(run.result?.code || run.result?.error || run.result?.detail);
  const approvalSteps = analysis?.policy?.approval_steps || [];

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border bg-muted/30 px-5 py-4">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            {run.workflow_id && (
              <Badge variant="outline">
                {formatWorkflow(run.workflow_id)}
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
            {analysis?.risk_level && (
              <Badge variant={priorityVariants[analysis.risk_level] || "secondary"}>
                Rủi ro: {riskLevelLabels[analysis.risk_level] || analysis.risk_level}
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
        {/* 1. Purchase proposal */}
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

        {/* 2. Expense claim proposal */}
        {proposal && "merchant" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-muted-foreground">Số tiền đề nghị</dt>
              <dd className="mt-0.5 text-sm font-semibold text-primary">
                {formatMoney(proposal.amount, proposal.currency)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Hạng mục</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {expenseCategoryLabels[proposal.category] || proposal.category}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Ngày chi / Đơn vị</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {proposal.expense_date} · {proposal.merchant}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Hóa đơn / Chứng từ</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                <Badge variant={proposal.has_receipt ? "success" : "warning"}>
                  {proposal.has_receipt ? "Có hóa đơn" : "Thiếu hóa đơn"}
                </Badge>
              </dd>
            </div>
          </dl>
        )}

        {/* 3. Leave request proposal */}
        {proposal && "leave_type" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-muted-foreground">Loại nghỉ</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {leaveTypeLabels[proposal.leave_type] || proposal.leave_type}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Thời gian</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {proposal.start_date} → {proposal.end_date}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Số ngày xin nghỉ</dt>
              <dd className="mt-0.5 text-sm font-semibold text-primary">{proposal.days} ngày</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Quỹ phép còn lại</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.remaining_balance_days} ngày</dd>
            </div>
          </dl>
        )}

        {/* 4. Access request proposal */}
        {proposal && "resource" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-muted-foreground">Hệ thống / Tài nguyên</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.resource}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Mức quyền</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {accessLevelLabels[proposal.access_level] || proposal.access_level}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Thời hạn cấp (JIT)</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.duration_days} ngày</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Đánh giá rủi ro</dt>
              <dd className="mt-0.5">
                <Badge variant={priorityVariants[proposal.risk_level] || "secondary"}>
                  {riskLevelLabels[proposal.risk_level] || proposal.risk_level}
                </Badge>
              </dd>
            </div>
          </dl>
        )}

        {/* 5. Document publish proposal */}
        {proposal && "document_title" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-xs text-muted-foreground">Tài liệu trình ban hành</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.document_title}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Phạm vi công bố (ACL phòng ban)</dt>
              <dd className="mt-1 flex flex-wrap gap-1">
                {proposal.target_departments.map((dept) => (
                  <Badge key={dept} variant="default">
                    {dept}
                  </Badge>
                ))}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Danh mục tài liệu</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.category || "Chưa phân loại"}</dd>
            </div>
          </dl>
        )}

        {/* 6. Onboarding proposal */}
        {proposal && "employee_name" in proposal && (
          <div className="space-y-3 rounded-lg border border-border bg-muted/35 p-3.5">
            <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-xs text-muted-foreground">Nhân sự mới</dt>
                <dd className="mt-0.5 text-sm font-semibold">{proposal.employee_name}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Vị trí</dt>
                <dd className="mt-0.5 text-sm font-semibold">{proposal.role_title}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Phòng ban</dt>
                <dd className="mt-0.5 text-sm font-semibold">{proposal.department}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Ngày nhận việc</dt>
                <dd className="mt-0.5 text-sm font-semibold">{proposal.start_date}</dd>
              </div>
            </dl>
            <div className="grid gap-2 border-t border-border pt-2.5 sm:grid-cols-2">
              <div>
                <span className="text-xs text-muted-foreground">Thiết bị cấp phát:</span>
                <div className="mt-1 flex flex-wrap gap-1">
                  {proposal.equipment_bundle.map((sku) => (
                    <Badge key={sku} variant="outline" className="font-mono">
                      {sku}
                    </Badge>
                  ))}
                </div>
              </div>
              <div>
                <span className="text-xs text-muted-foreground">Hệ thống cần tạo tài khoản:</span>
                <div className="mt-1 flex flex-wrap gap-1">
                  {proposal.systems.map((sys) => (
                    <Badge key={sys} variant="secondary">
                      {sys}
                    </Badge>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* 7. Vendor contract proposal */}
        {proposal && "vendor_name" in proposal && (
          <dl className="grid gap-3 rounded-lg border border-border bg-muted/35 p-3.5 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-muted-foreground">Nhà cung cấp / Đối tác</dt>
              <dd className="mt-0.5 text-sm font-semibold">{proposal.vendor_name}</dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Giá trị hợp đồng</dt>
              <dd className="mt-0.5 text-sm font-semibold text-primary">
                {formatMoney(proposal.contract_value, proposal.currency)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Thời hạn / Phạm vi</dt>
              <dd className="mt-0.5 text-sm font-semibold">
                {proposal.duration_months} tháng · {proposal.service_scope}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-muted-foreground">Thỏa thuận bảo mật (NDA)</dt>
              <dd className="mt-0.5">
                <Badge variant={proposal.has_nda ? "success" : "warning"}>
                  {proposal.has_nda ? "Đã có NDA" : "Chưa có NDA"}
                </Badge>
              </dd>
            </div>
          </dl>
        )}

        {/* 8. IT Ticket proposal */}
        {proposal && "summary" in proposal && !("document_title" in proposal) && (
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
              <Badge
                variant={(run.approval?.required_role || analysis.policy.approver_role) === "admin" ? "warning" : "outline"}
              >
                Cấp duyệt: {formatRole(run.approval?.required_role || analysis.policy.approver_role)}
              </Badge>
            )}
            {approvalSteps.length > 1 && (
              <Badge variant="info">
                Duyệt {approvalSteps.length} cấp ({approvalSteps.map(formatRole).join(" → ")})
              </Badge>
            )}
          </div>
        )}

        {analysis?.warnings && analysis.warnings.length > 0 && (
          <div className="space-y-1 rounded-lg border border-warning/30 bg-warning/10 px-3.5 py-2.5 text-xs text-warning">
            {analysis.warnings.map((warning, idx) => (
              <p key={idx} className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{warning}</span>
              </p>
            ))}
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
            <p className="text-xs font-medium text-muted-foreground">
              Tài liệu / Chính sách liên quan (RAG)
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
            <p className="text-xs font-medium text-muted-foreground">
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

        {((run.attachments && run.attachments.length > 0) || showUpload) && (
          <div className="space-y-2 rounded-lg border border-border bg-muted/20 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Paperclip className="h-3.5 w-3.5" />
                Chứng từ / Tài liệu đính kèm ({run.attachments?.length || 0})
              </span>
              {showUpload && (
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    aria-label="Loại chứng từ đính kèm"
                    value={attachmentKind}
                    onChange={(e) => setAttachmentKind(e.target.value)}
                    className="h-7 rounded-md border border-border bg-background px-2 text-xs text-foreground"
                  >
                    {Object.entries(ATTACHMENT_KIND_LABELS).map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                  <label className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted">
                    {uploadingAttachment ? <Spinner /> : <Upload className="h-3.5 w-3.5" />}
                    Đính kèm file
                    <input
                      type="file"
                      className="hidden"
                      accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.md,.docx,.csv,.xlsx"
                      disabled={uploadingAttachment}
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file && onUploadAttachment) {
                          onUploadAttachment(file, attachmentKind);
                        }
                        e.target.value = "";
                      }}
                    />
                  </label>
                </div>
              )}
            </div>
            {run.attachments && run.attachments.length > 0 && (
              <div className="grid gap-1.5 sm:grid-cols-2">
                {run.attachments.map((att) => (
                  <button
                    key={att.id}
                    type="button"
                    onClick={() =>
                      void openSource(att.url, att.filename, null).catch((err) =>
                        toast.error(errorMessage(err)),
                      )
                    }
                    className="flex cursor-pointer items-center justify-between gap-2 rounded-md border border-border bg-background/70 px-2.5 py-1.5 text-left text-xs transition-colors hover:border-primary/40 hover:bg-background"
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <Badge variant="outline">
                        {ATTACHMENT_KIND_LABELS[att.kind] || att.kind}
                      </Badge>
                      <span className="truncate font-medium text-foreground">{att.filename}</span>
                    </span>
                    <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {showResubmit && (
          <div className="space-y-2.5 rounded-lg border border-warning/30 bg-warning/10 p-3.5">
            <p className="text-xs font-semibold text-warning">
              Người duyệt yêu cầu bổ sung thông tin — hãy chỉnh sửa mô tả (hoặc đính kèm chứng từ ở trên) rồi gửi lại:
            </p>
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                value={resubmitText}
                maxLength={2000}
                onChange={(e) => setResubmitText(e.target.value)}
                placeholder="Cập nhật mô tả yêu cầu…"
                className="h-9 flex-1 bg-background text-xs"
              />
              <Button
                size="sm"
                disabled={resubmitting || !resubmitText.trim()}
                onClick={() => onResubmit?.(resubmitText.trim())}
              >
                {resubmitting ? <Spinner /> : <Send className="h-3.5 w-3.5" />}
                Gửi duyệt lại
              </Button>
            </div>
          </div>
        )}

        {run.approval?.decision && (
          <div className="space-y-1 rounded-lg border border-border bg-muted/30 px-3.5 py-2.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium">
                <MessageSquareText className="h-3.5 w-3.5 text-primary" />
                {run.approval.decision === "approve"
                  ? "Đã phê duyệt"
                  : run.approval.decision === "changes_requested"
                    ? "Đã yêu cầu bổ sung"
                    : "Đã từ chối"}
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

        {receipts.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-success/25 bg-success/10 px-3.5 py-2.5 text-xs">
            <Receipt className="h-4 w-4 text-success" />
            {receipts.map(({ key, label }) => (
              <span key={key}>
                {label}:{" "}
                <code className="rounded bg-background px-1.5 py-0.5 font-mono">
                  {String(run.result?.[key])}
                </code>
              </span>
            ))}
          </div>
        )}

        {hasErrorResult && receipts.length === 0 && (
          <div className="flex items-start gap-2 rounded-lg border border-danger/25 bg-danger/10 px-3.5 py-2.5 text-xs text-danger">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-0.5">
              <p className="font-medium">
                {formatAgentError(run.result?.code || run.result?.error, run.result?.detail)}
              </p>
              {run.result?.code && (
                <p className="text-xs opacity-85">
                  Mã hệ thống: <code className="font-mono">{run.result.code}</code>
                </p>
              )}
            </div>
          </div>
        )}

        {run.audit_events && run.audit_events.length > 0 && (
          <div className="space-y-3 rounded-xl border border-border bg-muted/20 p-4 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                <History className="h-3.5 w-3.5 text-primary" />
                Tiến trình xử lý
              </span>
              <span className="text-muted-foreground">{run.audit_events.length} mốc</span>
            </div>
            <ol className="relative space-y-3 pl-5 before:absolute before:bottom-1.5 before:left-[7px] before:top-1.5 before:w-px before:bg-border">
              {run.audit_events.map((event, idx) => {
                const isLast = idx === run.audit_events!.length - 1;
                const action = event.action;
                const dotColor =
                  action.includes("approved") ||
                  action.includes("approve") ||
                  action.includes("created") ||
                  action.includes("succeeded")
                    ? "bg-success"
                    : action.includes("reject") ||
                        action.includes("fail") ||
                        action.includes("invalid") ||
                        action.includes("insufficient") ||
                        action.includes("revoked") ||
                        action.includes("expired") ||
                        action.includes("denied")
                      ? "bg-danger"
                      : action.includes("warning") ||
                          action.includes("changes") ||
                          action.includes("reconciliation") ||
                          action.includes("requested")
                        ? "bg-warning"
                        : "bg-primary";

                return (
                  <li key={`${event.action}-${idx}`} className="relative flex flex-wrap items-baseline justify-between gap-2">
                    <span
                      aria-hidden="true"
                      className={`absolute -left-5 top-1 h-2.5 w-2.5 rounded-full ring-4 ring-card ${dotColor} ${isLast ? "scale-110" : "opacity-85"}`}
                    />
                    <span className="min-w-0 flex-1 text-foreground">
                      <span className={isLast ? "font-semibold" : "font-medium"}>
                        {auditActionLabels[event.action] || event.action}
                      </span>
                      {event.actor_name ? (
                        <span className="text-muted-foreground"> · {event.actor_name}</span>
                      ) : null}
                    </span>
                    <span className="shrink-0 text-muted-foreground">
                      {new Date(event.created_at).toLocaleString("vi-VN")}
                    </span>
                  </li>
                );
              })}
            </ol>
          </div>
        )}

        {children && <div className="border-t border-border pt-4">{children}</div>}
      </div>
    </Card>
  );
}

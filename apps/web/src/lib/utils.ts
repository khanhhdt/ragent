import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export const documentExtensions = ".pdf,.docx,.txt,.md,.html,.xlsx,.pptx";

export const statusLabels: Record<string, string> = {
  queued: "Đang chờ",
  running: "Đang xử lý",
  processing: "Đang xử lý",
  ready: "Sẵn sàng",
  failed: "Lỗi",
  superseded: "Đã thay thế",
  archived: "Đã lưu trữ",
  pending_approval: "Chờ phê duyệt",
  changes_requested: "Cần bổ sung",
  approved: "Đã duyệt",
  succeeded: "Hoàn tất",
  rejected: "Đã từ chối",
  rejected_pending: "Đang ghi nhận từ chối",
  denied: "Bị chặn",
  expired: "Hết hạn duyệt",
  cancelled: "Đã hủy",
  needs_reconciliation: "Cần đối soát",
};

export const agentErrorLabels: Record<string, string> = {
  invalid_purchase: "Không xác định được mã sản phẩm (SKU) hoặc số lượng hợp lệ (1–100).",
  insufficient_inventory: "Số lượng yêu cầu vượt quá tồn kho hiện tại.",
  invalid_expense: "Chưa xác định được số tiền hoàn ứng / thanh toán hợp lệ.",
  invalid_leave: "Chưa xác định được ngày nghỉ hoặc số ngày nghỉ hợp lệ (1–30 ngày).",
  insufficient_leave_balance: "Số ngày nghỉ phép năm yêu cầu vượt quá quỹ phép còn lại.",
  invalid_access: "Chưa xác định được hệ thống hoặc tài nguyên cần cấp quyền.",
  document_not_found: "Không tìm thấy tài liệu ở trạng thái Sẵn sàng để trình duyệt ban hành.",
  workflow_requires_rag: "Quy trình này yêu cầu bật mô-đun RAG / Thư viện tài liệu.",
  invalid_onboarding: "Chưa xác định được họ tên nhân sự mới cần onboarding.",
  invalid_vendor_contract: "Chưa xác định được tên nhà cung cấp hoặc giá trị hợp đồng.",
  approval_invalid: "Phê duyệt không còn hợp lệ hoặc quyền duyệt đã thay đổi.",
  tenant_provider_policy: "Chính sách bảo mật của tổ chức không cho phép gọi LLM bên ngoài.",
  workflow_unavailable: "Quy trình này hiện đã bị tắt hoặc không khả dụng.",
  requester_access_revoked: "Quyền truy cập của người tạo yêu cầu đã bị thu hồi.",
  workflow_retries_exhausted: "Hệ thống hết số lần thử lại khi gọi dịch vụ đích.",
  connector_rejected: "Hệ thống đích từ chối đề xuất này.",
  connector_conflict: "Xung đột khóa thực thi tại hệ thống đích; cần quản trị viên đối soát.",
  reconciled_not_found: "Đã đối soát với hệ thống đích: đơn/ticket chưa được tạo.",
};

export const auditActionLabels: Record<string, string> = {
  run_created: "Khởi tạo yêu cầu",
  approval_requested: "Gửi đề xuất chờ duyệt",
  approval_auto_approved: "Tự động duyệt theo chính sách",
  approval_expired: "Hết hạn phê duyệt",
  approval_sla_warning: "Cảnh báo sắp quá hạn duyệt (SLA)",
  step_1_approved: "Đã duyệt bước 1 (chuyển cấp tiếp theo)",
  step_2_approved: "Đã duyệt bước 2",
  changes_requested: "Người duyệt yêu cầu bổ sung thông tin",
  run_resubmitted: "Người yêu cầu đã chỉnh sửa & gửi lại",
  attachment_uploaded: "Đã đính kèm chứng từ / tài liệu",
  access_revoked: "Tự động thu hồi quyền JIT hết hạn",
  decision_approve: "Người duyệt đã phê duyệt",
  decision_reject: "Người duyệt đã từ chối",
  workflow_rejected: "Hoàn tất ghi nhận từ chối",
  workflow_cancelled: "Người yêu cầu đã hủy",
  order_created: "Đã tạo đơn hàng trên hệ thống đích",
  ticket_created: "Đã tạo ticket IT trên hệ thống đích",
  expense_created: "Đã ghi nhận phiếu thanh toán chi phí",
  leave_created: "Đã ghi nhận đơn nghỉ phép trên HRM",
  access_created: "Đã cấp quyền truy cập có thời hạn (JIT)",
  publish_created: "Đã công bố tài liệu & cập nhật quyền ACL phòng ban",
  onboarding_created: "Đã khởi tạo gói onboarding nhân sự mới",
  contract_created: "Đã lưu hồ sơ nhà cung cấp / hợp đồng",
  needs_reconciliation: "Chuyển sang trạng thái cần đối soát",
  reconciled_succeeded: "Đối soát thành công (đã có biên nhận)",
  reconciled_not_found: "Đối soát xong: không tồn tại trên hệ thống đích",
  invalid_purchase: "Dữ liệu mua hàng không hợp lệ",
  insufficient_inventory: "Không đủ hàng trong kho",
  invalid_expense: "Dữ liệu chi phí không hợp lệ",
  invalid_leave: "Dữ liệu nghỉ phép không hợp lệ",
  insufficient_leave_balance: "Không đủ quỹ ngày phép năm",
  invalid_access: "Dữ liệu xin quyền không hợp lệ",
  document_not_found: "Không tìm thấy tài liệu để ban hành",
  invalid_onboarding: "Dữ liệu onboarding không hợp lệ",
  invalid_vendor_contract: "Dữ liệu hợp đồng / nhà cung cấp không hợp lệ",
  approval_invalid: "Phê duyệt không hợp lệ",
  tenant_provider_policy: "Bị chặn bởi chính sách mô hình",
  requester_access_revoked: "Quyền người yêu cầu bị thu hồi",
  workflow_unavailable: "Quy trình không khả dụng",
  failed: "Thực thi thất bại",
};

export const ticketCategoryLabels: Record<string, string> = {
  network: "Mạng / VPN",
  hardware: "Phần cứng",
  software: "Phần mềm",
  access: "Tài khoản & Quyền",
  other: "Khác",
};

export const ticketPriorityLabels: Record<string, string> = {
  low: "Thấp",
  medium: "Trung bình",
  high: "Cao",
  urgent: "Khẩn cấp",
};

export const expenseCategoryLabels: Record<string, string> = {
  travel: "Công tác / Di chuyển",
  meal: "Ăn uống",
  client_entertainment: "Tiếp khách / Đối tác",
  office_supplies: "Văn phòng phẩm",
  software: "Phần mềm / SaaS",
  other: "Chi phí khác",
};

export const leaveTypeLabels: Record<string, string> = {
  annual: "Phép năm",
  sick: "Nghỉ ốm",
  business_trip: "Đi công tác",
  unpaid: "Nghỉ không lương",
  personal: "Việc riêng",
};

export const accessLevelLabels: Record<string, string> = {
  read: "Chỉ đọc (Read)",
  write: "Đọc & Ghi (Write)",
  admin: "Quản trị (Admin)",
};

export const riskLevelLabels: Record<string, string> = {
  low: "Thấp",
  medium: "Trung bình",
  high: "Cao",
};

export const policyReasonLabels: Record<string, string> = {
  standard_approval: "Yêu cầu quản lý phòng phê duyệt",
  auto_approved_within_limit: "Tự động duyệt (trong hạn mức)",
  escalated_high_value: "Chuyển cấp Quản trị viên duyệt (giá trị cao)",
  escalated_missing_receipt: "Chuyển cấp Quản trị viên duyệt (thiếu hóa đơn)",
  escalated_extended_leave: "Chuyển cấp Quản trị viên / HR duyệt (nghỉ ≥ 5 ngày)",
  escalated_high_risk_access: "Chuyển cấp Quản trị viên duyệt (quyền rủi ro cao / > 30 ngày)",
  escalated_cross_department: "Chuyển cấp Quản trị viên duyệt (phạm vi liên phòng ban)",
  escalated_missing_nda: "Chuyển cấp Quản trị viên / Pháp chế duyệt (chưa có NDA)",
  escalated_high_value_contract: "Chuyển cấp Quản trị viên duyệt (hợp đồng giá trị lớn / dài hạn)",
};

export function formatAgentError(code?: string, detail?: string): string {
  if (detail) return detail;
  if (!code) return "Có lỗi xảy ra trong quá trình xử lý.";
  return agentErrorLabels[code] || code;
}

export function formatMoney(amount: number, currency: string): string {
  if (currency === "VND") {
    return new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND", maximumFractionDigits: 0 }).format(amount);
  }
  return new Intl.NumberFormat("vi-VN", { style: "currency", currency }).format(amount);
}

export const mediaTypeLabels: Record<string, string> = {
  "application/pdf": "PDF",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "DOCX",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "XLSX",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation": "PPTX",
  "text/plain": "TXT",
  "text/markdown": "Markdown",
  "text/html": "HTML",
};

export function formatMediaType(value: string | null | undefined): string {
  if (!value) return "Tài liệu";
  return mediaTypeLabels[value] || value;
}

export function sourceMeta(page: number | null, pageEnd?: number | null, headings?: string[]): string {
  const parts: string[] = [];
  if (page) {
    parts.push(pageEnd && pageEnd !== page ? `Trang ${page}–${pageEnd}` : `Trang ${page}`);
  }
  const section = headings?.at(-1);
  if (section) parts.push(section);
  return parts.join(" · ");
}

export function splitCsv(text: string): string[] {
  return text
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
}

export function toggleItem(items: string[], value: string): string[] {
  return items.includes(value) ? items.filter((item) => item !== value) : [...items, value];
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function formatCurrency(cents: number, currency: string): string {
  return new Intl.NumberFormat("vi-VN", { style: "currency", currency }).format(cents / 100);
}

export function relevancePercent(score: number): number {
  return (1 / (1 + Math.exp(-score))) * 100;
}

export function formatRelevance(score: number): string {
  const pct = relevancePercent(score);
  if (pct < 1) return "<1%";
  return `${Math.round(pct)}%`;
}

export const roleLabels: Record<string, string> = {
  member: "Thành viên",
  employee: "Nhân viên",
  manager: "Quản lý",
  operator: "Vận hành",
  admin: "Quản trị viên",
};

export function formatRole(role: string | null | undefined): string {
  if (!role) return "";
  return roleLabels[role] || role;
}

export const documentCategoryLabels: Record<string, string> = {
  academic: "Học thuật",
  business: "Kinh doanh",
  finance: "Tài chính",
  legal: "Pháp lý",
  policy: "Chính sách",
  technical: "Kỹ thuật",
};

export function formatDocumentCategory(category: string | null | undefined): string {
  if (!category) return "";
  return documentCategoryLabels[category] || category;
}

export const workflowLabels: Record<string, string> = {
  purchase: "Đề xuất mua hàng",
  "it-ticket": "Hỗ trợ IT",
  "expense-claim": "Hoàn ứng / Chi phí",
  "leave-request": "Đơn nghỉ phép",
  "access-request": "Cấp quyền truy cập",
  "document-publish": "Ban hành tài liệu",
  onboarding: "Onboarding nhân sự",
  "vendor-contract": "Hợp đồng nhà cung cấp",
};

export function formatWorkflow(workflowId: string | null | undefined): string {
  if (!workflowId) return "Quy trình";
  return workflowLabels[workflowId] || workflowId;
}

export function getInitials(name: string): string {
  const cleaned = name.trim();
  if (!cleaned) return "U";
  const parts = cleaned.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const diffSec = Math.floor((Date.now() - date.getTime()) / 1000);
  if (diffSec < 45) return "Vừa xong";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin} phút trước`;
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return `${diffHours} giờ trước`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays === 1) return "Hôm qua";
  if (diffDays < 7) return `${diffDays} ngày trước`;
  return date.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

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
  decision_approve: "Quản lý đã phê duyệt",
  decision_reject: "Quản lý đã từ chối",
  workflow_rejected: "Hoàn tất ghi nhận từ chối",
  workflow_cancelled: "Người yêu cầu đã hủy",
  order_created: "Đã tạo đơn hàng trên hệ thống đích",
  ticket_created: "Đã tạo ticket IT trên hệ thống đích",
  needs_reconciliation: "Chuyển sang trạng thái cần đối soát",
  reconciled_succeeded: "Đối soát thành công (đã có biên nhận)",
  reconciled_not_found: "Đối soát xong: không tồn tại trên hệ thống đích",
  invalid_purchase: "Dữ liệu mua hàng không hợp lệ",
  insufficient_inventory: "Không đủ hàng trong kho",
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

export const policyReasonLabels: Record<string, string> = {
  standard_approval: "Yêu cầu quản lý phê duyệt",
  auto_approved_within_limit: "Tự động duyệt (trong hạn mức)",
  escalated_high_value: "Chuyển cấp Quản trị viên duyệt (giá trị cao)",
};

export function formatAgentError(code?: string, detail?: string): string {
  if (detail) return detail;
  if (!code) return "Có lỗi xảy ra trong quá trình xử lý.";
  return agentErrorLabels[code] || code;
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

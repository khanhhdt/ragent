import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export const documentExtensions = ".pdf,.docx,.txt,.md,.html,.xlsx,.pptx";

export const statusLabels: Record<string, string> = {
  queued: "Đang chờ",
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
  needs_reconciliation: "Cần đối soát",
};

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

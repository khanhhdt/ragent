import { Fragment, useEffect, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Download,
  ExternalLink,
  RefreshCw,
  ScrollText,
  Search,
  X,
} from "lucide-react";
import { api, source } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { AdminAuditResponse, WorkflowOption } from "@/lib/types";
import {
  auditActionLabels,
  errorMessage,
  formatDateTime,
  formatWorkflow,
} from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";

const PAGE_SIZE = 40;

export function AuditPage() {
  const navigate = useNavigate();
  const toast = useToast();

  const [search, setSearch] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [workflowId, setWorkflowId] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [offset, setOffset] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQ(search.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);

  const { data: workflows = [] } = useQuery({
    queryKey: queryKeys.agentWorkflows,
    queryFn: () => api<WorkflowOption[]>("/v1/agent/workflows").catch(() => []),
    staleTime: 60_000,
  });

  const queryParams = {
    q: debouncedQ,
    workflow_id: workflowId,
    action: actionFilter,
    from_date: fromDate,
    to_date: toDate,
    offset,
    limit: PAGE_SIZE,
  };

  function buildSearchParams(includePagination: boolean): URLSearchParams {
    const params = new URLSearchParams();
    if (debouncedQ) params.set("q", debouncedQ);
    if (workflowId) params.set("workflow_id", workflowId);
    if (actionFilter) params.set("action", actionFilter);
    if (fromDate) params.set("from_date", fromDate);
    if (toDate) params.set("to_date", toDate);
    if (includePagination) {
      params.set("offset", String(offset));
      params.set("limit", String(PAGE_SIZE));
    }
    return params;
  }

  const auditQuery = useQuery({
    queryKey: queryKeys.adminAudit(queryParams),
    queryFn: () => api<AdminAuditResponse>(`/v1/admin/audit?${buildSearchParams(true).toString()}`),
    placeholderData: keepPreviousData,
  });

  const items = auditQuery.data?.items ?? [];
  const total = auditQuery.data?.total ?? 0;
  const actions = auditQuery.data?.actions ?? [];
  const hasFilters = Boolean(debouncedQ || workflowId || actionFilter || fromDate || toDate);

  function resetFilters() {
    setSearch("");
    setDebouncedQ("");
    setWorkflowId("");
    setActionFilter("");
    setFromDate("");
    setToDate("");
    setOffset(0);
  }

  async function handleExportCsv() {
    setExporting(true);
    try {
      const qs = buildSearchParams(false).toString();
      const blob = await source(`/v1/admin/audit/export${qs ? `?${qs}` : ""}`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      const stamp = new Date().toISOString().slice(0, 10);
      link.href = url;
      link.download = `ragent-audit-${stamp}.csv`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      toast.success("Đã tải xuống nhật ký kiểm toán (.csv).");
    } catch (caught) {
      toast.error(`Không thể xuất CSV: ${errorMessage(caught)}`);
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative min-w-[210px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Tìm theo người thực hiện, mã yêu cầu, nội dung…"
              className="pl-9"
            />
          </div>

          <Select
            aria-label="Lọc quy trình"
            value={workflowId}
            onChange={(e) => {
              setWorkflowId(e.target.value);
              setOffset(0);
            }}
            className="w-44"
          >
            <option value="">Tất cả quy trình</option>
            {workflows.map((wf) => (
              <option key={wf.id} value={wf.id}>
                {formatWorkflow(wf.id)}
              </option>
            ))}
          </Select>

          <Select
            aria-label="Lọc hành động"
            value={actionFilter}
            onChange={(e) => {
              setActionFilter(e.target.value);
              setOffset(0);
            }}
            className="w-48"
          >
            <option value="">Tất cả hành động</option>
            {actions.map((act) => (
              <option key={act} value={act}>
                {auditActionLabels[act] || act}
              </option>
            ))}
          </Select>

          <Input
            type="date"
            aria-label="Từ ngày"
            value={fromDate}
            onChange={(e) => {
              setFromDate(e.target.value);
              setOffset(0);
            }}
            className="w-36"
          />
          <Input
            type="date"
            aria-label="Đến ngày"
            value={toDate}
            onChange={(e) => {
              setToDate(e.target.value);
              setOffset(0);
            }}
            className="w-36"
          />

          {hasFilters && (
            <Button variant="ghost" size="sm" className="gap-1 text-xs" onClick={resetFilters}>
              <X className="h-3.5 w-3.5" /> Xóa lọc
            </Button>
          )}

          <div className="ml-auto flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              onClick={() => void auditQuery.refetch()}
              disabled={auditQuery.isFetching}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${auditQuery.isFetching ? "animate-spin" : ""}`} />
              <span className="hidden sm:inline">Làm mới</span>
            </Button>
            <Button
              size="sm"
              className="gap-1.5"
              onClick={() => void handleExportCsv()}
              disabled={exporting || total === 0}
            >
              {exporting ? <Spinner className="h-3.5 w-3.5" /> : <Download className="h-3.5 w-3.5" />}
              Xuất CSV
            </Button>
          </div>
        </div>
      </Card>

      <ErrorAlert error={auditQuery.error ? errorMessage(auditQuery.error) : ""} />

      <Card className="overflow-hidden">
        {auditQuery.isLoading ? (
          <div className="p-4">
            <TableSkeleton rows={6} />
          </div>
        ) : items.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<ScrollText className="h-5 w-5" />}
              title="Không có sự kiện kiểm toán phù hợp"
              description={
                hasFilters
                  ? "Thử nới lỏng bộ lọc thời gian hoặc từ khóa tìm kiếm."
                  : "Các sự kiện phê duyệt, thực thi và đối soát quy trình sẽ được ghi nhận tự động tại đây."
              }
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-muted/40 text-muted-foreground">
                <tr>
                  <th className="px-4 py-3 font-medium">Thời gian</th>
                  <th className="px-4 py-3 font-medium">Người thực hiện</th>
                  <th className="px-4 py-3 font-medium">Hành động</th>
                  <th className="px-4 py-3 font-medium">Quy trình &amp; Yêu cầu</th>
                  <th className="px-4 py-3 text-right font-medium">Chi tiết</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/70">
                {items.map((row) => {
                  const isOpen = expandedId === row.id;
                  const hasDetails = row.details && Object.keys(row.details).length > 0;
                  return (
                    <Fragment key={row.id}>
                      <tr className="hover:bg-muted/35">
                        <td className="whitespace-nowrap px-4 py-3 font-mono text-[11px] text-muted-foreground">
                          {formatDateTime(row.created_at)}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 font-medium text-foreground">
                          {row.actor_name}
                        </td>
                        <td className="px-4 py-3">
                          <Badge variant="secondary">
                            {auditActionLabels[row.action] || row.action}
                          </Badge>
                        </td>
                        <td className="max-w-md px-4 py-3">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant="outline">{formatWorkflow(row.workflow_id)}</Badge>
                            <span className="text-[11px] text-muted-foreground">
                              {row.department}
                            </span>
                          </div>
                          <p className="mt-1 truncate text-foreground" title={row.request_snippet}>
                            {row.request_snippet || row.run_id}
                          </p>
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-right">
                          <div className="inline-flex items-center gap-1">
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-7 gap-1 px-2 text-xs"
                              onClick={() => void navigate(`/requests/${row.run_id}`)}
                            >
                              Yêu cầu <ExternalLink className="h-3 w-3" />
                            </Button>
                            {hasDetails && (
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7"
                                aria-label="Xem dữ liệu chi tiết JSON"
                                onClick={() => setExpandedId(isOpen ? null : row.id)}
                              >
                                {isOpen ? (
                                  <ChevronUp className="h-3.5 w-3.5" />
                                ) : (
                                  <ChevronDown className="h-3.5 w-3.5" />
                                )}
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isOpen && hasDetails && (
                        <tr className="bg-muted/25">
                          <td colSpan={5} className="px-4 py-3">
                            <pre className="max-h-48 overflow-auto rounded-lg border border-border bg-card p-3 font-mono text-[11px] text-foreground">
                              {JSON.stringify(row.details, null, 2)}
                            </pre>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {total > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-3 text-xs text-muted-foreground">
            <span>
              Hiển thị {offset + 1}–{Math.min(offset + items.length, total)} trên tổng {total} sự
              kiện
            </span>
            <div className="flex items-center gap-1.5">
              <Button
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2 text-xs"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              >
                <ChevronLeft className="h-3.5 w-3.5" /> Trước
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2 text-xs"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
              >
                Sau <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}

import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import {
  ArrowRight,
  Bell,
  BookOpen,
  CalendarClock,
  Clock,
  FileText,
  Layers,
  MessageSquare,
  Plus,
  ShieldCheck,
  Sparkles,
  Upload,
  Workflow,
} from "lucide-react";
import { api } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { HomeSummary, Profile } from "@/lib/types";
import {
  errorMessage,
  formatDocumentCategory,
  formatRelativeTime,
  formatRole,
  formatWorkflow,
} from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorAlert } from "@/components/ui/empty";
import { CardListSkeleton } from "@/components/ui/skeleton";

interface HomePageProps {
  profile: Profile;
  onOpenNotifications: () => void;
}

function greetingByHour(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Chào buổi sáng";
  if (hour < 18) return "Chào buổi chiều";
  return "Chào buổi tối";
}

function formatExpiryShort(iso: string): string {
  const diffMs = new Date(iso).getTime() - Date.now();
  if (Number.isNaN(diffMs)) return "";
  if (diffMs <= 0) return "Đã quá hạn";
  const hours = Math.floor(diffMs / 3_600_000);
  if (hours >= 24) return `Còn ${Math.floor(hours / 24)} ngày`;
  if (hours >= 1) return `Còn ${hours} giờ`;
  return `Còn ${Math.max(1, Math.floor(diffMs / 60_000))} phút`;
}

export function HomePage({ profile, onOpenNotifications }: HomePageProps) {
  const navigate = useNavigate();

  const { data, isLoading, error } = useQuery({
    queryKey: queryKeys.homeSummary,
    queryFn: () => api<HomeSummary>("/v1/home/summary"),
    refetchInterval: 20_000,
  });

  const displayName = profile.display_name || "bạn";
  const canApprove = Boolean(
    profile.features.agent && (profile.can_approve ?? profile.role === "manager"),
  );
  const counts = data?.counts;

  return (
    <div className="space-y-6">
      {/* Welcome & quick actions header */}
      <Card className="relative overflow-hidden border-border bg-gradient-to-br from-card via-card to-primary-soft/35 p-5 sm:p-6">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="secondary">{profile.department}</Badge>
              <Badge variant="outline">{formatRole(profile.role)}</Badge>
              {profile.job_title && (
                <span className="text-xs text-muted-foreground">{profile.job_title}</span>
              )}
            </div>
            <h2 className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">
              {greetingByHour()}, {displayName}
            </h2>
            <p className="text-sm text-muted-foreground">
              Tổng hợp nhanh các phê duyệt, yêu cầu đang xử lý, tài liệu mới cập nhật và hội thoại
              gần đây của bạn.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {profile.features.rag && (
              <Button className="gap-1.5" onClick={() => void navigate("/ask")}>
                <Sparkles className="h-4 w-4" />
                Hỏi đáp tài liệu
              </Button>
            )}
            {profile.features.agent && (
              <Button
                variant="outline"
                className="gap-1.5"
                onClick={() => void navigate("/requests")}
              >
                <Plus className="h-4 w-4" />
                Tạo yêu cầu
              </Button>
            )}
            {profile.features.rag && (
              <Button variant="outline" className="gap-1.5" onClick={() => void navigate("/docs")}>
                <Upload className="h-4 w-4" />
                Tải tài liệu
              </Button>
            )}
          </div>
        </div>
      </Card>

      {error && <ErrorAlert error={errorMessage(error)} />}

      {/* Active Out-of-Office delegation notice */}
      {data && data.active_delegations.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-primary/25 bg-primary-soft/45 px-4 py-3 text-xs">
          <div className="flex items-center gap-2.5 text-foreground">
            <CalendarClock className="h-4 w-4 shrink-0 text-primary" />
            <div className="space-y-0.5">
              {data.active_delegations.slice(0, 2).map((d) => (
                <p key={d.id}>
                  {d.direction === "outgoing" ? (
                    <>
                      Bạn đang ủy quyền phê duyệt cho <strong>{d.delegate_name}</strong> (
                      {d.workflow_id ? formatWorkflow(d.workflow_id) : "tất cả quy trình"}) ·{" "}
                      <span className="text-muted-foreground">{formatExpiryShort(d.expires_at)}</span>
                    </>
                  ) : (
                    <>
                      <strong>{d.delegator_name}</strong> đang ủy quyền phê duyệt cho bạn (
                      {d.workflow_id ? formatWorkflow(d.workflow_id) : "tất cả quy trình"}) ·{" "}
                      <span className="text-muted-foreground">{formatExpiryShort(d.expires_at)}</span>
                    </>
                  )}
                </p>
              ))}
            </div>
          </div>
          {canApprove && (
            <Button
              variant="ghost"
              size="sm"
              className="h-7 gap-1 text-xs"
              onClick={() => void navigate("/approvals")}
            >
              Quản lý ủy quyền <ArrowRight className="h-3 w-3" />
            </Button>
          )}
        </div>
      )}

      {/* KPI Strip */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {canApprove ? (
          <button
            type="button"
            onClick={() => void navigate("/approvals")}
            className="group cursor-pointer rounded-xl border border-border bg-card p-4 text-left transition-colors hover:border-warning/50 hover:bg-muted/30"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">Chờ tôi phê duyệt</span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-warning/15 text-warning">
                <ShieldCheck className="h-4 w-4" />
              </span>
            </div>
            <p className="mt-2 text-2xl font-semibold tabular-nums text-foreground">
              {counts ? counts.pending_approvals : "–"}
            </p>
            <p className="mt-1 text-xs text-muted-foreground group-hover:text-foreground">
              Xem danh sách phê duyệt →
            </p>
          </button>
        ) : (
          <button
            type="button"
            onClick={() => void navigate("/ask")}
            className="group cursor-pointer rounded-xl border border-border bg-card p-4 text-left transition-colors hover:border-primary/40 hover:bg-muted/30"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">Hội thoại gần đây</span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary-soft text-primary-soft-foreground">
                <MessageSquare className="h-4 w-4" />
              </span>
            </div>
            <p className="mt-2 text-2xl font-semibold tabular-nums text-foreground">
              {data ? data.recent_conversations.length : "–"}
            </p>
            <p className="mt-1 text-xs text-muted-foreground group-hover:text-foreground">
              Tiếp tục hỏi đáp →
            </p>
          </button>
        )}

        <button
          type="button"
          onClick={() => void navigate("/requests")}
          className="group cursor-pointer rounded-xl border border-border bg-card p-4 text-left transition-colors hover:border-primary/40 hover:bg-muted/30"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-muted-foreground">Yêu cầu đang xử lý</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary-soft text-primary-soft-foreground">
              <Workflow className="h-4 w-4" />
            </span>
          </div>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-foreground">
            {counts ? counts.my_active_runs : "–"}
          </p>
          <p className="mt-1 text-xs text-muted-foreground group-hover:text-foreground">
            Theo dõi yêu cầu của tôi →
          </p>
        </button>

        <button
          type="button"
          onClick={() => void navigate("/docs")}
          className="group cursor-pointer rounded-xl border border-border bg-card p-4 text-left transition-colors hover:border-primary/40 hover:bg-muted/30"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-muted-foreground">Tài liệu được truy cập</span>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-success/15 text-success">
              <BookOpen className="h-4 w-4" />
            </span>
          </div>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-foreground">
            {counts ? counts.total_documents : "–"}
          </p>
          <p className="mt-1 text-xs text-muted-foreground group-hover:text-foreground">
            Mở thư viện tài liệu →
          </p>
        </button>

        <button
          type="button"
          onClick={onOpenNotifications}
          className="group cursor-pointer rounded-xl border border-border bg-card p-4 text-left transition-colors hover:border-primary/40 hover:bg-muted/30"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-muted-foreground">
              {counts && counts.active_jobs > 0 ? "Tác vụ nền / Thông báo" : "Thông báo chưa đọc"}
            </span>
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-muted text-foreground">
              {counts && counts.active_jobs > 0 ? (
                <Layers className="h-4 w-4 text-primary" />
              ) : (
                <Bell className="h-4 w-4" />
              )}
            </span>
          </div>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-foreground">
            {counts ? counts.unread_notifications : "–"}
            {counts && counts.active_jobs > 0 && (
              <span className="ml-2 text-xs font-medium text-primary">
                · {counts.active_jobs} đang chạy
              </span>
            )}
          </p>
          <p className="mt-1 text-xs text-muted-foreground group-hover:text-foreground">
            Mở trung tâm thông báo →
          </p>
        </button>
      </div>

      {/* Main 2-column content grid */}
      {isLoading ? (
        <div className="grid gap-6 lg:grid-cols-2">
          <CardListSkeleton rows={3} />
          <CardListSkeleton rows={3} />
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          {/* Left Column: Pending Approvals (if approver) + My Recent Runs */}
          <div className="space-y-6">
            {canApprove && (
              <Card className="p-5">
                <div className="mb-3.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-warning" />
                    <h3 className="text-sm font-semibold text-foreground">Cần phê duyệt ngay</h3>
                    {(counts?.pending_approvals ?? 0) > 0 && (
                      <Badge variant="warning">{counts?.pending_approvals}</Badge>
                    )}
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-7 gap-1 text-xs"
                    onClick={() => void navigate("/approvals")}
                  >
                    Xem tất cả <ArrowRight className="h-3 w-3" />
                  </Button>
                </div>

                {!data?.pending_approvals.length ? (
                  <EmptyState
                    icon={<ShieldCheck className="h-5 w-5" />}
                    title="Không có yêu cầu chờ duyệt"
                    description="Bạn đã xử lý hết các đề xuất thuộc phòng ban hoặc phạm vi được ủy quyền."
                  />
                ) : (
                  <div className="space-y-2">
                    {data.pending_approvals.map((item) => (
                      <button
                        key={item.approval_id}
                        type="button"
                        onClick={() => void navigate("/approvals")}
                        className="flex w-full cursor-pointer items-start justify-between gap-3 rounded-xl border border-border/80 bg-background/50 p-3 text-left transition-colors hover:border-warning/40 hover:bg-muted/50"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant="secondary">{formatWorkflow(item.workflow_id)}</Badge>
                            <span className="text-xs text-muted-foreground">
                              {item.requester_name} · {item.department}
                            </span>
                          </div>
                          <p className="line-clamp-2 text-sm font-medium text-foreground">
                            {item.request}
                          </p>
                        </div>
                        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-warning">
                          <Clock className="h-3 w-3" />
                          {formatExpiryShort(item.expires_at)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </Card>
            )}

            {profile.features.agent && (
              <Card className="p-5">
                <div className="mb-3.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Workflow className="h-4 w-4 text-primary" />
                    <h3 className="text-sm font-semibold text-foreground">
                      Yêu cầu gần đây của tôi
                    </h3>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-7 gap-1 text-xs"
                    onClick={() => void navigate("/requests")}
                  >
                    Tất cả <ArrowRight className="h-3 w-3" />
                  </Button>
                </div>

                {!data?.my_recent_runs.length ? (
                  <EmptyState
                    icon={<Workflow className="h-5 w-5" />}
                    title="Chưa có yêu cầu nào"
                    description="Tạo yêu cầu mua hàng, nghỉ phép, thanh toán chi phí hoặc hỗ trợ IT."
                    action={
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => void navigate("/requests")}
                      >
                        Tạo yêu cầu đầu tiên
                      </Button>
                    }
                  />
                ) : (
                  <div className="space-y-2">
                    {data.my_recent_runs.map((run) => (
                      <button
                        key={run.id}
                        type="button"
                        onClick={() => void navigate(`/requests/${run.id}`)}
                        className="flex w-full cursor-pointer items-start justify-between gap-3 rounded-xl border border-border/80 bg-background/50 p-3 text-left transition-colors hover:bg-muted/50"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant="secondary">{formatWorkflow(run.workflow_id)}</Badge>
                            <StatusBadge value={run.status} />
                          </div>
                          <p className="line-clamp-1 text-sm font-medium text-foreground">
                            {run.request}
                          </p>
                        </div>
                        <span className="shrink-0 text-[11px] text-muted-foreground">
                          {formatRelativeTime(run.updated_at)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </Card>
            )}
          </div>

          {/* Right Column: Recent Documents + Recent Conversations */}
          <div className="space-y-6">
            {profile.features.rag && (
              <Card className="p-5">
                <div className="mb-3.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <FileText className="h-4 w-4 text-success" />
                    <h3 className="text-sm font-semibold text-foreground">Tài liệu mới cập nhật</h3>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-7 gap-1 text-xs"
                    onClick={() => void navigate("/docs")}
                  >
                    Thư viện <ArrowRight className="h-3 w-3" />
                  </Button>
                </div>

                {!data?.recent_documents.length ? (
                  <EmptyState
                    icon={<BookOpen className="h-5 w-5" />}
                    title="Chưa có tài liệu nào"
                    description="Tải lên PDF, Word, Excel hoặc Markdown để bắt đầu tra cứu tri thức."
                    action={
                      <Button size="sm" variant="outline" onClick={() => void navigate("/docs")}>
                        Tải tài liệu lên
                      </Button>
                    }
                  />
                ) : (
                  <div className="space-y-2">
                    {data.recent_documents.map((doc) => (
                      <button
                        key={doc.id}
                        type="button"
                        onClick={() => void navigate("/docs")}
                        className="flex w-full cursor-pointer items-start justify-between gap-3 rounded-xl border border-border/80 bg-background/50 p-3 text-left transition-colors hover:bg-muted/50"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <p className="truncate text-sm font-medium text-foreground">{doc.title}</p>
                          <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                            <StatusBadge value={doc.status} />
                            {doc.category && (
                              <Badge variant="outline">
                                {formatDocumentCategory(doc.category)}
                              </Badge>
                            )}
                            <span>· {doc.owner_name}</span>
                          </div>
                        </div>
                        <span className="shrink-0 text-[11px] text-muted-foreground">
                          {formatRelativeTime(doc.updated_at)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </Card>
            )}

            {profile.features.rag && (
              <Card className="p-5">
                <div className="mb-3.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <MessageSquare className="h-4 w-4 text-primary" />
                    <h3 className="text-sm font-semibold text-foreground">Hội thoại gần nhất</h3>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-7 gap-1 text-xs"
                    onClick={() => void navigate("/ask")}
                  >
                    Hỏi mới <ArrowRight className="h-3 w-3" />
                  </Button>
                </div>

                {!data?.recent_conversations.length ? (
                  <EmptyState
                    icon={<MessageSquare className="h-5 w-5" />}
                    title="Chưa có hội thoại nào"
                    description="Đặt câu hỏi đầu tiên dựa trên kho tài liệu nội bộ có trích dẫn nguồn."
                    action={
                      <Button size="sm" variant="outline" onClick={() => void navigate("/ask")}>
                        Bắt đầu hỏi đáp
                      </Button>
                    }
                  />
                ) : (
                  <div className="space-y-2">
                    {data.recent_conversations.map((convo) => (
                      <button
                        key={convo.id}
                        type="button"
                        onClick={() => void navigate(`/ask/${convo.id}`)}
                        className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-xl border border-border/80 bg-background/50 p-3 text-left transition-colors hover:bg-muted/50"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <p className="truncate text-sm font-medium text-foreground">
                            {convo.title}
                          </p>
                          <p className="text-xs text-muted-foreground">
                            {convo.message_count} lượt trao đổi
                          </p>
                        </div>
                        <span className="shrink-0 text-[11px] text-muted-foreground">
                          {formatRelativeTime(convo.updated_at)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </Card>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

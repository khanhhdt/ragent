import { ArrowRight, BookOpen, MessageSquare, Sparkles, UserCog, Workflow } from "lucide-react";
import type { Profile } from "@/lib/types";
import { formatRole } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

interface OnboardingDialogProps {
  open: boolean;
  profile: Profile;
  onClose: () => void;
  onNavigate: (path: string) => void;
  onOpenProfile: () => void;
}

export function OnboardingDialog({
  open,
  profile,
  onClose,
  onNavigate,
  onOpenProfile,
}: OnboardingDialogProps) {
  const displayName = profile.display_name || "bạn";

  const steps = [
    {
      icon: UserCog,
      title: "1. Cá nhân hóa hồ sơ & giao diện",
      description:
        "Cập nhật ảnh đại diện, chức danh, mật khẩu tạm (nếu được quản trị viên cấp) và mật độ hiển thị.",
      actionLabel: "Mở hồ sơ",
      onClick: () => {
        onClose();
        onOpenProfile();
      },
    },
    ...(profile.features.rag
      ? [
          {
            icon: MessageSquare,
            title: "2. Hỏi đáp tài liệu có trích dẫn",
            description:
              "Tra cứu chính sách, quy trình nội bộ với câu trả lời trích dẫn trực tiếp từng trang gốc. Có sẵn mẫu câu hỏi theo phòng ban.",
            actionLabel: "Thử hỏi đáp",
            onClick: () => {
              onClose();
              onNavigate("/ask");
            },
          },
          {
            icon: BookOpen,
            title: "3. Đánh dấu & quản lý tài liệu",
            description:
              "Tải lên PDF/Word/Excel, đánh dấu (Bookmark) các tài liệu hay tra cứu và phân quyền đọc theo phòng ban.",
            actionLabel: "Mở thư viện",
            onClick: () => {
              onClose();
              onNavigate("/docs");
            },
          },
        ]
      : []),
    ...(profile.features.agent
      ? [
          {
            icon: Workflow,
            title: profile.features.rag
              ? "4. Khởi tạo quy trình nghiệp vụ tự động"
              : "2. Khởi tạo quy trình nghiệp vụ tự động",
            description:
              "Gửi đề xuất mua sắm, nghỉ phép, hoàn ứng, hỗ trợ IT và theo dõi trạng thái phê duyệt theo thời gian thực.",
            actionLabel: "Tạo yêu cầu",
            onClick: () => {
              onClose();
              onNavigate("/requests");
            },
          },
        ]
      : []),
  ];

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-xl">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-primary-soft text-primary">
              <Sparkles className="h-4 w-4" />
            </span>
            <Badge variant="secondary">{profile.department}</Badge>
            <Badge variant="outline">{formatRole(profile.role)}</Badge>
          </div>
          <DialogTitle className="text-lg">Chào mừng {displayName} đến với Ragent!</DialogTitle>
          <DialogDescription>
            Tài khoản của bạn đã sẵn sàng hoạt động trong phạm vi phân quyền của phòng{" "}
            <strong className="text-foreground">{profile.department}</strong>. Dưới đây là những
            điểm khởi đầu nhanh giúp bạn làm việc hiệu quả ngay hôm nay:
          </DialogDescription>
        </div>

        <div className="mt-4 space-y-2.5">
          {steps.map((step) => {
            const Icon = step.icon;
            return (
              <div
                key={step.title}
                className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-muted/25 p-3.5 sm:flex-row sm:items-center"
              >
                <div className="flex items-start gap-3">
                  <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-card text-primary shadow-2xs ring-1 ring-border">
                    <Icon className="h-4 w-4" />
                  </span>
                  <div className="space-y-0.5">
                    <p className="text-xs font-semibold text-foreground">{step.title}</p>
                    <p className="text-xs leading-relaxed text-muted-foreground">
                      {step.description}
                    </p>
                  </div>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  className="shrink-0 gap-1 self-end text-xs sm:self-center"
                  onClick={step.onClick}
                >
                  {step.actionLabel}
                  <ArrowRight className="h-3 w-3" />
                </Button>
              </div>
            );
          })}
        </div>

        <div className="mt-5 flex items-center justify-between gap-3 border-t border-border pt-4">
          <p className="text-xs text-muted-foreground">
            Mẹo: Nhấn <kbd className="rounded border border-border bg-muted px-1 py-0.5 font-mono text-[11px]">?</kbd> bất cứ lúc nào để xem phím tắt.
          </p>
          <Button onClick={onClose}>Bắt đầu làm việc</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

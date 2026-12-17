import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { Bug, HelpCircle, Lightbulb, MessageSquarePlus, Send } from "lucide-react";
import { api, json } from "@/lib/api";
import { errorMessage } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Textarea } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";

type FeedbackKind = "bug" | "suggestion" | "question";

interface SupportFeedbackDialogProps {
  open: boolean;
  pagePath: string;
  onClose: () => void;
}

const KINDS: { value: FeedbackKind; label: string; icon: typeof Bug }[] = [
  { value: "bug", label: "Báo lỗi", icon: Bug },
  { value: "suggestion", label: "Đề xuất cải tiến", icon: Lightbulb },
  { value: "question", label: "Cần hỗ trợ", icon: HelpCircle },
];

export function SupportFeedbackDialog({
  open,
  pagePath,
  onClose,
}: SupportFeedbackDialogProps) {
  const toast = useToast();
  const [kind, setKind] = useState<FeedbackKind>("suggestion");
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState("");

  const submitMutation = useMutation({
    mutationFn: () =>
      api<{ id: string }>(
        "/v1/support/feedback",
        json("POST", {
          kind,
          subject: subject.trim(),
          description: description.trim(),
          page_path: pagePath,
        }),
      ),
    onSuccess: (res) => {
      toast.success(`Đã gửi phản hồi thành công (mã #${res.id.slice(0, 8)}).`);
      setSubject("");
      setDescription("");
      setError("");
      onClose();
    },
    onError: (err) => setError(errorMessage(err)),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (subject.trim().length < 3) {
      setError("Vui lòng nhập tiêu đề tối thiểu 3 ký tự.");
      return;
    }
    if (description.trim().length < 5) {
      setError("Vui lòng mô tả chi tiết tối thiểu 5 ký tự.");
      return;
    }
    submitMutation.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-lg">
        <div className="flex items-center gap-2.5">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-primary-soft text-primary-soft-foreground">
            <MessageSquarePlus className="h-4.5 w-4.5" />
          </span>
          <div>
            <DialogTitle>Góp ý &amp; Báo lỗi nhanh</DialogTitle>
            <DialogDescription className="mt-0.5 text-xs">
              Gửi trực tiếp tới quản trị viên nội bộ. Đường dẫn hiện tại ({pagePath}) sẽ được đính
              kèm tự động.
            </DialogDescription>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          <ErrorAlert error={error} />

          <div className="space-y-1.5">
            <span className="block text-xs font-medium text-foreground">Phân loại</span>
            <div className="grid grid-cols-3 gap-2">
              {KINDS.map((opt) => {
                const Icon = opt.icon;
                const active = kind === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setKind(opt.value)}
                    className={`flex cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-2.5 py-2 text-xs font-medium transition-colors ${
                      active
                        ? "border-primary bg-primary-soft text-primary-soft-foreground"
                        : "border-border bg-card text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5 shrink-0" />
                    <span>{opt.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="support-subject" className="block text-xs font-medium text-foreground">
              Tiêu đề ngắn gọn
            </label>
            <Input
              id="support-subject"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              maxLength={200}
              placeholder="Ví dụ: Không xem trước được file PDF scan hoặc đề xuất tính năng mới…"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="support-description"
              className="block text-xs font-medium text-foreground"
            >
              Mô tả chi tiết
            </label>
            <Textarea
              id="support-description"
              rows={4}
              maxLength={4000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Mô tả bước thao tác, kỳ vọng của bạn hoặc thông báo lỗi gặp phải…"
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={onClose}>
              Hủy
            </Button>
            <Button type="submit" className="gap-1.5" disabled={submitMutation.isPending}>
              {submitMutation.isPending ? (
                <Spinner className="h-3.5 w-3.5" />
              ) : (
                <Send className="h-3.5 w-3.5" />
              )}
              Gửi phản hồi
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

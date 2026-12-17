import { Keyboard } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

interface ShortcutsDialogProps {
  open: boolean;
  onClose: () => void;
  isMac?: boolean;
}

const GROUPS = [
  {
    title: "Điều hướng chung",
    items: [
      { keys: ["⌘/Ctrl", "K"], description: "Mở bảng lệnh nhanh (chuyển trang, đổi giao diện)" },
      { keys: ["?"], description: "Mở bảng phím tắt nhanh này" },
      { keys: ["Esc"], description: "Đóng hộp thoại, ngăn kéo hoặc menu đang mở" },
    ],
  },
  {
    title: "Hỏi đáp & Tìm kiếm",
    items: [
      { keys: ["Enter"], description: "Gửi câu hỏi hoặc thực hiện tìm kiếm" },
      { keys: ["Shift", "Enter"], description: "Xuống dòng trong ô soạn câu hỏi" },
    ],
  },
  {
    title: "Phê duyệt (dành cho Quản lý / Admin)",
    items: [
      { keys: ["J", "K"], description: "Di chuyển xuống / lên trong danh sách chờ duyệt" },
      { keys: ["A"], description: "Phê duyệt nhanh đề xuất đang chọn" },
      { keys: ["R"], description: "Mở hộp thoại nhập lý do từ chối" },
    ],
  },
];

export function ShortcutsDialog({ open, onClose, isMac = false }: ShortcutsDialogProps) {
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-lg">
        <div className="flex items-center gap-2.5">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-primary-soft text-primary-soft-foreground">
            <Keyboard className="h-4.5 w-4.5" />
          </span>
          <div>
            <DialogTitle>Bảng phím tắt</DialogTitle>
            <DialogDescription className="mt-0.5 text-xs">
              Thao tác nhanh hơn trên toàn bộ không gian làm việc Ragent.
            </DialogDescription>
          </div>
        </div>

        <div className="mt-5 space-y-5">
          {GROUPS.map((group) => (
            <div key={group.title} className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {group.title}
              </h3>
              <div className="divide-y divide-border/70 rounded-xl border border-border bg-muted/20">
                {group.items.map((item) => (
                  <div
                    key={item.description}
                    className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs"
                  >
                    <span className="text-foreground">{item.description}</span>
                    <div className="flex shrink-0 items-center gap-1">
                      {item.keys.map((rawKey) => {
                        const label =
                          rawKey === "⌘/Ctrl" ? (isMac ? "⌘" : "Ctrl") : rawKey;
                        return (
                          <kbd
                            key={rawKey}
                            className="inline-flex min-w-6 items-center justify-center rounded-md border border-border bg-card px-1.5 py-0.5 font-mono text-[11px] font-semibold text-foreground shadow-2xs"
                          >
                            {label}
                          </kbd>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}

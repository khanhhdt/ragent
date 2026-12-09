import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Search, Moon, Sun, CornerDownLeft } from "lucide-react";
import { cn } from "@/lib/utils";

export interface CommandItem {
  id: string;
  label: string;
  group: string;
  icon: ReactNode;
  shortcut?: string;
  onSelect: () => void;
}

export function CommandMenu({
  open,
  onClose,
  items,
  dark,
  onToggleTheme,
}: {
  open: boolean;
  onClose: () => void;
  items: CommandItem[];
  dark: boolean;
  onToggleTheme: () => void;
}) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const allItems = useMemo<CommandItem[]>(
    () => [
      ...items,
      {
        id: "toggle-theme",
        label: dark ? "Chuyển giao diện Sáng" : "Chuyển giao diện Tối",
        group: "Giao diện",
        icon: dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />,
        onSelect: onToggleTheme,
      },
    ],
    [items, dark, onToggleTheme],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allItems;
    return allItems.filter((item) => item.label.toLowerCase().includes(q) || item.group.toLowerCase().includes(q));
  }, [allItems, query]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setActiveIndex(0);
    }
  }, [open]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        setActiveIndex((prev) => (filtered.length ? (prev + 1) % filtered.length : 0));
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setActiveIndex((prev) => (filtered.length ? (prev - 1 + filtered.length) % filtered.length : 0));
      } else if (event.key === "Enter" && filtered[activeIndex]) {
        event.preventDefault();
        filtered[activeIndex].onSelect();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, filtered, activeIndex, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center pt-[14vh] px-4" role="dialog" aria-modal="true" aria-label="Bảng lệnh nhanh">
      <div className="fixed inset-0 bg-black/45 backdrop-blur-[1px]" onClick={onClose} aria-hidden="true" />
      <div className="relative z-10 w-full max-w-lg overflow-hidden rounded-2xl border border-border bg-card shadow-2xl">
        <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
          <Search className="h-4 w-4 text-muted-foreground" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Phím tắt màn hình hoặc thao tác…"
            className="w-full bg-transparent text-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          <kbd className="rounded border border-border bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">ESC</kbd>
        </div>
        <div className="max-h-80 overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <p className="py-8 text-center text-sm text-muted-foreground">Không tìm thấy lệnh phù hợp.</p>
          ) : (
            filtered.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => {
                  item.onSelect();
                  onClose();
                }}
                className={cn(
                  "flex w-full cursor-pointer items-center justify-between rounded-lg px-3 py-2.5 text-left text-sm transition-colors",
                  idx === activeIndex ? "bg-accent text-accent-foreground" : "text-foreground hover:bg-muted/70",
                )}
              >
                <span className="flex items-center gap-2.5">
                  <span className="text-muted-foreground">{item.icon}</span>
                  <span>{item.label}</span>
                </span>
                <span className="flex items-center gap-2 text-xs text-muted-foreground">
                  <span>{item.group}</span>
                  {idx === activeIndex && <CornerDownLeft className="h-3.5 w-3.5" />}
                </span>
              </button>
            ))
          )}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-muted/40 px-4 py-2 text-[11px] text-muted-foreground">
          <span>↑↓ Di chuyển · Enter Chọn · ESC Đóng</span>
          <span className="font-mono">Ctrl + K / Cmd + K</span>
        </div>
      </div>
    </div>
  );
}

import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Check, CornerDownLeft, Monitor, Moon, Search, Sun } from "lucide-react";
import { cn } from "@/lib/utils";

export type ThemeMode = "light" | "dark" | "system";

export interface CommandItem {
  id: string;
  label: string;
  group: string;
  icon: ReactNode;
  shortcut?: string;
  active?: boolean;
  onSelect: () => void;
}

export function CommandMenu({
  open,
  onClose,
  items,
  themeMode,
  onSelectTheme,
}: {
  open: boolean;
  onClose: () => void;
  items: CommandItem[];
  themeMode: ThemeMode;
  onSelectTheme: (mode: ThemeMode) => void;
}) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const allItems = useMemo<CommandItem[]>(
    () => [
      ...items,
      {
        id: "theme-light",
        label: "Giao diện Sáng",
        group: "Giao diện",
        icon: <Sun className="h-4 w-4" />,
        active: themeMode === "light",
        onSelect: () => onSelectTheme("light"),
      },
      {
        id: "theme-dark",
        label: "Giao diện Tối",
        group: "Giao diện",
        icon: <Moon className="h-4 w-4" />,
        active: themeMode === "dark",
        onSelect: () => onSelectTheme("dark"),
      },
      {
        id: "theme-system",
        label: "Giao diện theo hệ thống",
        group: "Giao diện",
        icon: <Monitor className="h-4 w-4" />,
        active: themeMode === "system",
        onSelect: () => onSelectTheme("system"),
      },
    ],
    [items, themeMode, onSelectTheme],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allItems;
    return allItems.filter(
      (item) => item.label.toLowerCase().includes(q) || item.group.toLowerCase().includes(q),
    );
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

  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          className={cn(
            "fixed inset-0 z-50 bg-black/45 backdrop-blur-[2px]",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 duration-150",
          )}
        />
        <DialogPrimitive.Content
          onKeyDown={(event) => {
            if (event.key === "ArrowDown") {
              event.preventDefault();
              setActiveIndex((prev) => (filtered.length ? (prev + 1) % filtered.length : 0));
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              setActiveIndex((prev) =>
                filtered.length ? (prev - 1 + filtered.length) % filtered.length : 0,
              );
            } else if (event.key === "Enter" && filtered[activeIndex]) {
              event.preventDefault();
              filtered[activeIndex].onSelect();
              onClose();
            }
          }}
          className={cn(
            "fixed left-1/2 top-[14vh] z-50 w-[calc(100%-2rem)] max-w-lg -translate-x-1/2",
            "overflow-hidden rounded-2xl border border-border bg-card shadow-pop focus:outline-none",
            "data-[state=open]:animate-in data-[state=closed]:animate-out",
            "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
            "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 duration-150",
          )}
        >
          <DialogPrimitive.Title className="sr-only">Bảng lệnh nhanh</DialogPrimitive.Title>
          <DialogPrimitive.Description className="sr-only">
            Tìm nhanh màn hình, thao tác hoặc đổi giao diện
          </DialogPrimitive.Description>
          <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
            <Search className="h-4 w-4 text-muted-foreground" />
            <input
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Tìm màn hình, thao tác nhanh hoặc giao diện…"
              className="w-full bg-transparent text-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
            />
            <kbd className="rounded-md border border-border bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
              ESC
            </kbd>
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
                    idx === activeIndex
                      ? "bg-primary-soft text-primary-soft-foreground"
                      : "text-foreground hover:bg-muted/70",
                  )}
                >
                  <span className="flex items-center gap-2.5">
                    <span
                      className={cn(
                        idx === activeIndex
                          ? "text-primary-soft-foreground"
                          : "text-muted-foreground",
                      )}
                    >
                      {item.icon}
                    </span>
                    <span className="font-medium">{item.label}</span>
                  </span>
                  <span className="flex items-center gap-2 text-xs text-muted-foreground">
                    {item.active && <Check className="h-3.5 w-3.5 text-primary" />}
                    <span>{item.group}</span>
                    {idx === activeIndex && <CornerDownLeft className="h-3.5 w-3.5 text-primary" />}
                  </span>
                </button>
              ))
            )}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-muted/40 px-4 py-2 text-xs text-muted-foreground">
            <span>↑↓ Di chuyển · Enter Chọn · ESC Đóng</span>
            <span className="font-mono">Ctrl + K / Cmd + K</span>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

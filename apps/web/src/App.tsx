import { useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  BookOpen,
  Boxes,
  CircleUserRound,
  Command,
  FlaskConical,
  LogOut,
  Menu,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  ShieldCheck,
  Sun,
  Workflow,
  X,
} from "lucide-react";
import { api, auth, initializeAuth } from "@/lib/api";
import type { Profile, Tab } from "@/lib/types";
import { cn, errorMessage } from "@/lib/utils";
import { CommandMenu, type CommandItem } from "@/components/command-menu";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { AgentPage } from "@/features/agent/AgentPage";
import { ApprovalsPage } from "@/features/approvals/ApprovalsPage";
import { AskWorkspace } from "@/features/ask/AskWorkspace";
import { DocumentsPage } from "@/features/documents/DocumentsPage";
import { EvalPage } from "@/features/eval/EvalPage";

const NAV_ITEMS: { id: Tab; label: string; description: string; icon: typeof MessageSquare }[] = [
  {
    id: "ask",
    label: "Hỏi đáp & Tìm kiếm",
    description: "Tra cứu tài liệu có trích dẫn trong phạm vi quyền truy cập.",
    icon: MessageSquare,
  },
  {
    id: "docs",
    label: "Thư viện tài liệu",
    description: "Tải lên, quản lý phiên bản, metadata nghiệp vụ và phân quyền đọc.",
    icon: BookOpen,
  },
  {
    id: "agent",
    label: "Yêu cầu nghiệp vụ",
    description: "Khởi tạo quy trình tự động có kiểm soát và theo dõi phê duyệt.",
    icon: Workflow,
  },
  {
    id: "approval",
    label: "Phê duyệt",
    description: "Xem xét và quyết định các đề xuất từ phòng ban của bạn.",
    icon: ShieldCheck,
  },
  {
    id: "eval",
    label: "Đánh giá",
    description: "Đo lường chất lượng truy xuất hybrid và trích dẫn trên tập chuẩn.",
    icon: FlaskConical,
  },
];

function BrandMark() {
  return (
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-xs">
      <Boxes className="h-5 w-5" strokeWidth={1.8} />
    </span>
  );
}

export function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("ask");
  const [collapsed, setCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [askResetSignal, setAskResetSignal] = useState(0);
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const isMac = useMemo(
    () => typeof navigator !== "undefined" && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent),
    [],
  );

  const toggleTheme = () => {
    setDark((prev) => {
      const next = !prev;
      document.documentElement.classList.toggle("dark", next);
      localStorage.setItem("ragent-theme", next ? "dark" : "light");
      document
        .querySelector('meta[name="theme-color"]')
        ?.setAttribute("content", next ? "#09090b" : "#fafafa");
      return next;
    });
  };

  useEffect(() => {
    void initializeAuth()
      .then(async (authenticated) => {
        if (authenticated) {
          const account = await api<Profile>("/v1/me");
          if (!account.features.rag) setTab("agent");
          setProfile(account);
        }
      })
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setReady(true));
  }, []);

  const canApprove = Boolean(profile?.features.agent && (profile.can_approve ?? profile.role === "manager"));

  useEffect(() => {
    if (!canApprove) return;
    const refresh = () => {
      if (document.visibilityState === "visible") {
        void api<unknown[]>("/v1/approvals")
          .then((items) => setPendingApprovals(items.length))
          .catch(() => undefined);
      }
    };
    refresh();
    const timer = setInterval(refresh, 10_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [canApprove]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCmdOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const visibleNav = useMemo(() => {
    if (!profile) return [];
    return NAV_ITEMS.filter(
      (item) =>
        (item.id === "agent" || item.id === "approval" ? profile.features.agent : profile.features.rag) &&
        (item.id !== "approval" || canApprove) &&
        (item.id !== "eval" || profile.role === "operator"),
    );
  }, [profile, canApprove]);

  const commandItems = useMemo<CommandItem[]>(() => {
    const navCommands: CommandItem[] = visibleNav.map((item) => {
      const Icon = item.icon;
      return {
        id: `nav-${item.id}`,
        label: item.label,
        group: "Điều hướng",
        icon: <Icon className="h-4 w-4" />,
        onSelect: () => setTab(item.id),
      };
    });
    if (profile?.features.rag) {
      navCommands.unshift({
        id: "new-chat",
        label: "Tạo phiên mới",
        group: "Thao tác nhanh",
        icon: <Plus className="h-4 w-4" />,
        onSelect: () => {
          setTab("ask");
          setAskResetSignal((n) => n + 1);
        },
      });
    }
    return navCommands;
  }, [visibleNav, profile]);

  if (!profile) {
    return (
      <main className="relative flex min-h-screen items-center justify-center bg-background p-4">
        <div className="absolute right-4 top-4">
          <Button variant="ghost" size="icon" onClick={toggleTheme} aria-label="Đổi giao diện sáng tối">
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>
        </div>
        <Card className="w-full max-w-md p-8 shadow-lg">
          <div className="flex items-center gap-3">
            <BrandMark />
            <div>
              <h1 className="text-xl font-bold tracking-tight">Ragent</h1>
              <p className="text-xs text-muted-foreground">Enterprise AI Knowledge & Workflows</p>
            </div>
          </div>
          <p className="mt-5 text-sm leading-relaxed text-muted-foreground">
            Không gian tra cứu tài liệu có trích dẫn theo phân quyền và xử lý yêu cầu nghiệp vụ nội bộ.
          </p>
          <ErrorAlert error={error} className="mt-4" />
          <div className="mt-6">
            {ready && auth ? (
              <Button size="lg" className="w-full" onClick={() => void auth.login()}>
                Đăng nhập qua SSO <ArrowRight className="h-4 w-4" />
              </Button>
            ) : !ready ? (
              <div role="status" className="flex items-center justify-center gap-2 py-2 text-sm text-muted-foreground">
                <Spinner /> Đang kết nối phiên đăng nhập…
              </div>
            ) : null}
          </div>
        </Card>
      </main>
    );
  }

  const currentNav = visibleNav.find((item) => item.id === tab) || visibleNav[0];
  const username = String(auth.tokenParsed?.preferred_username || "Người dùng");

  const sidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col">
      <div className={cn("flex h-14 items-center gap-3 border-b border-sidebar-border px-3.5", collapsed && !isMobile && "justify-center px-2")}>
        <BrandMark />
        {(!collapsed || isMobile) && (
          <div className="min-w-0 flex-1">
            <strong className="block truncate text-sm font-bold tracking-tight">Ragent</strong>
          </div>
        )}
        {isMobile && (
          <Button variant="ghost" size="icon" onClick={() => setMobileMenuOpen(false)} aria-label="Đóng menu">
            <X className="h-4 w-4" />
          </Button>
        )}
      </div>

      <nav className="flex-1 space-y-1 p-2.5" aria-label="Điều hướng chính">
        {visibleNav.map(({ id, label, icon: Icon }) => {
          const active = id === tab;
          const badgeCount = id === "approval" ? pendingApprovals : 0;
          return (
            <button
              key={id}
              type="button"
              title={collapsed && !isMobile ? label : undefined}
              aria-current={active ? "page" : undefined}
              onClick={() => {
                setTab(id);
                setMobileMenuOpen(false);
              }}
              className={cn(
                "relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium transition-colors",
                collapsed && !isMobile && "justify-center px-2",
                active
                  ? "bg-accent text-accent-foreground shadow-2xs"
                  : "text-muted-foreground hover:bg-muted/80 hover:text-foreground",
              )}
            >
              <span className="relative shrink-0">
                <Icon className="h-4 w-4" />
                {collapsed && !isMobile && badgeCount > 0 && (
                  <span
                    className="absolute -right-1.5 -top-1.5 h-2 w-2 rounded-full bg-amber-500 ring-2 ring-sidebar"
                    aria-label={`${badgeCount} chờ duyệt`}
                  />
                )}
              </span>
              {(!collapsed || isMobile) && <span className="flex-1 truncate text-left">{label}</span>}
              {(!collapsed || isMobile) && badgeCount > 0 && (
                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-amber-500/15 px-1.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                  {badgeCount > 99 ? "99+" : badgeCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="border-t border-sidebar-border p-3">
        <div className={cn("flex items-center gap-2.5", collapsed && !isMobile && "justify-center")}>
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent text-accent-foreground">
            <CircleUserRound className="h-5 w-5" />
          </span>
          {(!collapsed || isMobile) && (
            <div className="min-w-0 flex-1">
              <strong className="block truncate text-xs font-semibold">{username}</strong>
              <span className="block truncate text-[11px] text-muted-foreground">
                {profile.department} · {profile.role}
              </span>
            </div>
          )}
          {(!collapsed || isMobile) && (
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              title="Đăng xuất"
              aria-label="Đăng xuất"
              onClick={() => void auth.logout()}
            >
              <LogOut className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Desktop sidebar */}
      <aside
        className={cn(
          "sticky top-0 hidden h-screen shrink-0 border-r border-sidebar-border bg-sidebar transition-[width] duration-200 lg:block",
          collapsed ? "w-[68px]" : "w-60",
        )}
      >
        {sidebarContent(false)}
      </aside>

      {/* Mobile drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-black/45" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative z-10 h-full w-64 border-r border-sidebar-border bg-sidebar shadow-2xl">
            {sidebarContent(true)}
          </aside>
        </div>
      )}

      {/* Main workspace */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-border bg-card/85 px-4 backdrop-blur-md sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 lg:hidden"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Mở menu"
            >
              <Menu className="h-4 w-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="hidden h-8 w-8 lg:inline-flex"
              onClick={() => setCollapsed((v) => !v)}
              aria-label={collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}
            >
              {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
            </Button>
            <div className="min-w-0">
              <h1 className="truncate text-sm font-semibold sm:text-base">{currentNav?.label}</h1>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {profile.model === "fake" && (
              <Badge variant="warning" className="hidden sm:inline-flex">
                <FlaskConical className="h-3 w-3" /> Chế độ mô phỏng
              </Badge>
            )}
            <Button
              variant="outline"
              size="sm"
              className="hidden gap-2 border-border bg-card text-foreground shadow-2xs hover:bg-muted/70 sm:inline-flex"
              title="Mở bảng phím tắt nhanh (Ctrl + K hoặc Cmd + K)"
              onClick={() => setCmdOpen(true)}
            >
              <Command className="h-3.5 w-3.5 text-muted-foreground" />
              <span>Phím tắt</span>
              <span className="inline-flex items-center gap-1">
                <kbd className="rounded-md border border-input bg-muted px-1.5 py-0.5 font-mono text-[11px] font-semibold text-foreground shadow-2xs">
                  {isMac ? "Cmd" : "Ctrl"}
                </kbd>
                <span className="text-[11px] text-muted-foreground">+</span>
                <kbd className="rounded-md border border-input bg-muted px-1.5 py-0.5 font-mono text-[11px] font-semibold text-foreground shadow-2xs">
                  K
                </kbd>
              </span>
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8"
              onClick={toggleTheme}
              aria-label="Đổi giao diện sáng tối"
              title={dark ? "Chế độ sáng" : "Chế độ tối"}
            >
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
          </div>
        </header>

        <main
          className={cn(
            tab === "ask"
              ? "flex h-[calc(100vh-3.5rem)] w-full flex-col overflow-hidden"
              : "mx-auto w-full max-w-[1360px] flex-1 px-4 py-6 sm:px-6 lg:px-8",
          )}
        >
          {tab !== "ask" && currentNav?.description && (
            <p className="mb-5 text-sm text-muted-foreground">{currentNav.description}</p>
          )}
          {profile.features.rag && (
            <div hidden={tab !== "ask"} className="h-full min-h-0">
              <AskWorkspace resetSignal={askResetSignal} isActive={tab === "ask"} />
            </div>
          )}
          {tab === "docs" && <DocumentsPage currentMemberId={profile.id} />}
          {profile.features.agent && (
            <div hidden={tab !== "agent"}>
              <AgentPage profile={profile} />
            </div>
          )}
          {tab === "approval" && <ApprovalsPage onCountChange={setPendingApprovals} />}
          {tab === "eval" && <EvalPage />}
        </main>
      </div>

      <CommandMenu
        open={cmdOpen}
        onClose={() => setCmdOpen(false)}
        items={commandItems}
        dark={dark}
        onToggleTheme={toggleTheme}
      />
    </div>
  );
}

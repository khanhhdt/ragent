import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  BookOpen,
  Boxes,
  FileSearch,
  FlaskConical,
  Lock,
  LogOut,
  Menu,
  MessageSquare,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  ShieldCheck,
  Sun,
  Workflow,
  X,
} from "lucide-react";
import { api, auth, initializeAuth } from "@/lib/api";
import type { Profile, Tab } from "@/lib/types";
import { cn, errorMessage, formatRole, getInitials } from "@/lib/utils";
import { CommandMenu, type CommandItem, type ThemeMode } from "@/components/command-menu";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { AgentPage } from "@/features/agent/AgentPage";
import { ApprovalsPage } from "@/features/approvals/ApprovalsPage";
import { AskWorkspace } from "@/features/ask/AskWorkspace";
import { DocumentsPage } from "@/features/documents/DocumentsPage";
import { EvalPage } from "@/features/eval/EvalPage";

type NavGroup = "Tri thức" | "Quy trình" | "Quản trị";

interface NavItem {
  id: Tab;
  label: string;
  description: string;
  group: NavGroup;
  icon: typeof MessageSquare;
}

const NAV_ITEMS: NavItem[] = [
  {
    id: "ask",
    label: "Hỏi đáp & Tìm kiếm",
    description: "Tra cứu tài liệu có trích dẫn trong phạm vi quyền truy cập.",
    group: "Tri thức",
    icon: MessageSquare,
  },
  {
    id: "docs",
    label: "Thư viện tài liệu",
    description: "Tải lên, quản lý phiên bản, metadata nghiệp vụ và phân quyền đọc.",
    group: "Tri thức",
    icon: BookOpen,
  },
  {
    id: "agent",
    label: "Yêu cầu nghiệp vụ",
    description: "Khởi tạo quy trình tự động có kiểm soát và theo dõi phê duyệt.",
    group: "Quy trình",
    icon: Workflow,
  },
  {
    id: "approval",
    label: "Phê duyệt",
    description: "Xem xét và quyết định các đề xuất từ phòng ban của bạn.",
    group: "Quy trình",
    icon: ShieldCheck,
  },
  {
    id: "eval",
    label: "Đánh giá",
    description: "Đo lường chất lượng truy xuất hybrid và trích dẫn trên tập chuẩn.",
    group: "Quản trị",
    icon: FlaskConical,
  },
];

const THEME_STORAGE_KEY = "ragent-theme";
const SIDEBAR_STORAGE_KEY = "ragent-sidebar-collapsed";

function readInitialTheme(): ThemeMode {
  if (typeof window === "undefined") return "system";
  const saved = localStorage.getItem(THEME_STORAGE_KEY);
  if (saved === "light" || saved === "dark" || saved === "system") return saved;
  return "system";
}

function applyTheme(mode: ThemeMode) {
  const prefersDark =
    typeof window !== "undefined" &&
    window.matchMedia &&
    window.matchMedia("(prefers-color-scheme: dark)").matches;
  const isDark = mode === "dark" || (mode === "system" && prefersDark);
  document.documentElement.classList.toggle("dark", isDark);
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", isDark ? "#09090c" : "#f8f8fa");
}

function BrandMark({ size = "md" }: { size?: "sm" | "md" | "lg" }) {
  return (
    <span
      className={cn(
        "flex shrink-0 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-xs",
        size === "sm" && "h-7 w-7 rounded-lg",
        size === "md" && "h-9 w-9",
        size === "lg" && "h-11 w-11 rounded-2xl",
      )}
    >
      <Boxes
        className={cn(
          size === "sm" && "h-4 w-4",
          size === "md" && "h-5 w-5",
          size === "lg" && "h-6 w-6",
        )}
        strokeWidth={1.85}
      />
    </span>
  );
}

function ThemeSwitcher({
  mode,
  onChange,
}: {
  mode: ThemeMode;
  onChange: (mode: ThemeMode) => void;
}) {
  const nextCycle: ThemeMode = mode === "light" ? "dark" : mode === "dark" ? "system" : "light";
  const cycleTitle =
    mode === "light"
      ? "Giao diện Sáng (bấm để đổi sang Tối)"
      : mode === "dark"
        ? "Giao diện Tối (bấm để theo hệ thống)"
        : "Theo hệ thống (bấm để đổi sang Sáng)";

  return (
    <>
      <div
        role="group"
        aria-label="Chế độ giao diện"
        className="hidden items-center rounded-lg border border-border bg-muted/70 p-0.5 sm:inline-flex"
      >
        {(
          [
            { id: "light", label: "Sáng", icon: Sun },
            { id: "system", label: "Hệ thống", icon: Monitor },
            { id: "dark", label: "Tối", icon: Moon },
          ] as const
        ).map(({ id, label, icon: Icon }) => {
          const active = mode === id;
          return (
            <button
              key={id}
              type="button"
              aria-pressed={active}
              aria-label={`Giao diện ${label}`}
              title={`Giao diện ${label}`}
              onClick={() => onChange(id)}
              className={cn(
                "inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-md transition-colors",
                active
                  ? "bg-card text-primary shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon className="h-3.5 w-3.5" />
            </button>
          );
        })}
      </div>
      <Button
        variant="ghost"
        size="icon"
        className="h-8 w-8 sm:hidden"
        onClick={() => onChange(nextCycle)}
        aria-label={cycleTitle}
        title={cycleTitle}
      >
        {mode === "dark" ? (
          <Moon className="h-4 w-4" />
        ) : mode === "light" ? (
          <Sun className="h-4 w-4" />
        ) : (
          <Monitor className="h-4 w-4" />
        )}
      </Button>
    </>
  );
}

export function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("ask");
  const [collapsed, setCollapsed] = useState(() => {
    if (typeof window === "undefined") return false;
    return localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
  });
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [askResetSignal, setAskResetSignal] = useState(0);
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [themeMode, setThemeMode] = useState<ThemeMode>(readInitialTheme);

  const isMac = useMemo(
    () => typeof navigator !== "undefined" && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent),
    [],
  );

  const selectTheme = useCallback((next: ThemeMode) => {
    setThemeMode(next);
    localStorage.setItem(THEME_STORAGE_KEY, next);
    applyTheme(next);
  }, []);

  useEffect(() => {
    applyTheme(themeMode);
    if (themeMode !== "system" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const handler = () => applyTheme("system");
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, [themeMode]);

  const toggleSidebar = useCallback(() => {
    setCollapsed((prev) => {
      const next = !prev;
      localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? "1" : "0");
      return next;
    });
  }, []);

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

  const navGroups = useMemo(() => {
    const groups: { name: NavGroup; items: NavItem[] }[] = [];
    for (const item of visibleNav) {
      let group = groups.find((g) => g.name === item.group);
      if (!group) {
        group = { name: item.group, items: [] };
        groups.push(group);
      }
      group.items.push(item);
    }
    return groups;
  }, [visibleNav]);

  const currentNav = visibleNav.find((item) => item.id === tab) || visibleNav[0];

  useEffect(() => {
    if (!profile) {
      document.title = "Đăng nhập · Ragent";
    } else if (currentNav) {
      document.title = `${currentNav.label} · Ragent`;
    } else {
      document.title = "Ragent · Tri thức nội bộ";
    }
  }, [profile, currentNav]);

  const commandItems = useMemo<CommandItem[]>(() => {
    const navCommands: CommandItem[] = visibleNav.map((item) => {
      const Icon = item.icon;
      return {
        id: `nav-${item.id}`,
        label: item.label,
        group: "Điều hướng",
        icon: <Icon className="h-4 w-4" />,
        active: item.id === tab,
        onSelect: () => setTab(item.id),
      };
    });
    if (profile?.features.rag) {
      navCommands.unshift({
        id: "new-chat",
        label: "Tạo phiên hỏi đáp mới",
        group: "Thao tác nhanh",
        icon: <Plus className="h-4 w-4" />,
        onSelect: () => {
          setTab("ask");
          setAskResetSignal((n) => n + 1);
        },
      });
    }
    return navCommands;
  }, [visibleNav, profile, tab]);

  if (!profile) {
    return (
      <main className="relative grid min-h-screen bg-background lg:grid-cols-[1.08fr_1fr]">
        <div className="absolute right-4 top-4 z-10">
          <ThemeSwitcher mode={themeMode} onChange={selectTheme} />
        </div>

        {/* Left brand showcase panel */}
        <section className="relative hidden flex-col justify-between overflow-hidden bg-gradient-to-br from-primary via-primary to-indigo-950 p-12 text-primary-foreground lg:flex">
          <div
            className="pointer-events-none absolute -right-24 -top-24 h-80 w-80 rounded-full bg-white/10 blur-3xl"
            aria-hidden="true"
          />
          <div
            className="pointer-events-none absolute -bottom-24 -left-24 h-80 w-80 rounded-full bg-indigo-400/20 blur-3xl"
            aria-hidden="true"
          />

          <div className="relative flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/15 backdrop-blur-sm">
              <Boxes className="h-5 w-5 text-white" strokeWidth={1.85} />
            </span>
            <div>
              <strong className="block text-base font-bold tracking-tight">Ragent</strong>
              <span className="text-xs text-white/75">Enterprise AI Knowledge & Workflows</span>
            </div>
          </div>

          <div className="relative max-w-lg space-y-6">
            <h1 className="text-3xl font-bold leading-tight tracking-tight">
              Tra cứu tri thức nội bộ có trích dẫn & tự động hóa quy trình an toàn.
            </h1>
            <ul className="space-y-4 text-sm text-white/90">
              <li className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/15">
                  <FileSearch className="h-4 w-4" />
                </span>
                <div>
                  <strong className="block font-semibold text-white">Trả lời kèm trích dẫn từng trang</strong>
                  <span className="text-xs text-white/75">
                    Đối chiếu trực tiếp đoạn văn bản gốc từ PDF, DOCX, bảng biểu trong kho nội bộ.
                  </span>
                </div>
              </li>
              <li className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/15">
                  <Lock className="h-4 w-4" />
                </span>
                <div>
                  <strong className="block font-semibold text-white">Phân quyền nghiêm ngặt theo ACL</strong>
                  <span className="text-xs text-white/75">
                    Chỉ tìm kiếm và hiển thị dữ liệu thuộc phạm vi phòng ban và tài khoản được cấp quyền.
                  </span>
                </div>
              </li>
              <li className="flex items-start gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/15">
                  <ShieldCheck className="h-4 w-4" />
                </span>
                <div>
                  <strong className="block font-semibold text-white">Quy trình nghiệp vụ có phê duyệt</strong>
                  <span className="text-xs text-white/75">
                    Khởi tạo yêu cầu mua sắm, hoàn ứng, nghỉ phép, cấp quyền với nhật ký kiểm toán đầy đủ.
                  </span>
                </div>
              </li>
            </ul>
          </div>

          <p className="relative text-xs text-white/65">
            Xác thực tập trung qua SSO doanh nghiệp (OIDC / PKCE)
          </p>
        </section>

        {/* Right SSO login panel */}
        <section className="flex items-center justify-center p-6 sm:p-10">
          <Card className="w-full max-w-md p-8 shadow-sm">
            <div className="flex items-center gap-3">
              <BrandMark size="lg" />
              <div>
                <h2 className="text-xl font-bold tracking-tight">Đăng nhập Ragent</h2>
                <p className="text-xs text-muted-foreground">Không gian làm việc nội bộ</p>
              </div>
            </div>
            <p className="mt-5 text-sm leading-relaxed text-muted-foreground">
              Sử dụng tài khoản SSO của tổ chức để truy cập kho tài liệu, trợ lý hỏi đáp và hệ thống phê duyệt quy trình.
            </p>
            <ErrorAlert error={error} className="mt-4" />
            <div className="mt-6">
              {ready && auth ? (
                <Button size="lg" className="w-full" onClick={() => void auth.login()}>
                  Đăng nhập qua SSO <ArrowRight className="h-4 w-4" />
                </Button>
              ) : !ready ? (
                <div role="status" className="flex items-center justify-center gap-2 py-2.5 text-sm text-muted-foreground">
                  <Spinner className="text-primary" /> Đang kết nối phiên đăng nhập…
                </div>
              ) : null}
            </div>
          </Card>
        </section>
      </main>
    );
  }

  const username = String(auth.tokenParsed?.preferred_username || "Người dùng");
  const initials = getInitials(username);
  const roleDisplay = formatRole(profile.role);

  const sidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col">
      <div
        className={cn(
          "flex h-14 items-center gap-2.5 border-b border-sidebar-border px-3.5",
          collapsed && !isMobile && "justify-center px-2",
        )}
      >
        <BrandMark size="sm" />
        {(!collapsed || isMobile) && (
          <div className="min-w-0 flex-1">
            <strong className="block truncate text-sm font-bold tracking-tight text-foreground">
              Ragent
            </strong>
          </div>
        )}
        {isMobile && (
          <Button variant="ghost" size="icon" onClick={() => setMobileMenuOpen(false)} aria-label="Đóng menu">
            <X className="h-4 w-4" />
          </Button>
        )}
      </div>

      <nav className="flex-1 space-y-4 overflow-y-auto p-2.5" aria-label="Điều hướng chính">
        {navGroups.map((group, groupIdx) => (
          <div key={group.name} className="space-y-1">
            {!collapsed || isMobile ? (
              <p className="px-2.5 pb-1 pt-1 text-xs font-medium text-muted-foreground">
                {group.name}
              </p>
            ) : groupIdx > 0 ? (
              <div className="mx-2 my-2 border-t border-sidebar-border" aria-hidden="true" />
            ) : null}

            {group.items.map(({ id, label, icon: Icon }) => {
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
                    "relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors",
                    collapsed && !isMobile && "justify-center px-2",
                    active
                      ? "bg-primary-soft font-semibold text-primary"
                      : "font-medium text-muted-foreground hover:bg-muted/90 hover:text-foreground",
                  )}
                >
                  <span className="relative shrink-0">
                    <Icon className="h-4 w-4" />
                    {collapsed && !isMobile && badgeCount > 0 && (
                      <span
                        className="absolute -right-1.5 -top-1.5 h-2 w-2 rounded-full bg-warning ring-2 ring-sidebar"
                        aria-label={`${badgeCount} chờ duyệt`}
                      />
                    )}
                  </span>
                  {(!collapsed || isMobile) && <span className="flex-1 truncate text-left">{label}</span>}
                  {(!collapsed || isMobile) && badgeCount > 0 && (
                    <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-warning/15 px-1.5 text-xs font-semibold text-warning">
                      {badgeCount > 99 ? "99+" : badgeCount}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="border-t border-sidebar-border p-3">
        <div
          className={cn(
            "flex items-center gap-2.5",
            collapsed && !isMobile && "flex-col justify-center gap-2",
          )}
        >
          <span
            title={collapsed && !isMobile ? `${username} · ${profile.department} · ${roleDisplay}` : undefined}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary-soft text-xs font-semibold text-primary ring-1 ring-primary/15"
          >
            {initials}
          </span>
          {(!collapsed || isMobile) && (
            <div className="min-w-0 flex-1">
              <strong className="block truncate text-xs font-semibold text-foreground">{username}</strong>
              <span className="block truncate text-xs text-muted-foreground">
                {profile.department} · {roleDisplay}
              </span>
            </div>
          )}
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8 shrink-0 text-muted-foreground hover:text-foreground"
            title="Đăng xuất"
            aria-label="Đăng xuất"
            onClick={() => void auth.logout()}
          >
            <LogOut className="h-4 w-4" />
          </Button>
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
          <div className="fixed inset-0 bg-black/45 backdrop-blur-[1px]" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative z-10 h-full w-64 border-r border-sidebar-border bg-sidebar shadow-pop">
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
              onClick={toggleSidebar}
              aria-label={collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}
              title={collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}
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
            <button
              type="button"
              onClick={() => setCmdOpen(true)}
              title="Mở bảng lệnh nhanh (Ctrl + K hoặc Cmd + K)"
              className="hidden h-9 w-56 cursor-pointer items-center justify-between gap-2 rounded-lg border border-border bg-muted/50 px-3 text-xs text-muted-foreground transition-colors hover:border-input hover:bg-muted/90 hover:text-foreground md:inline-flex lg:w-64"
            >
              <span className="inline-flex items-center gap-2 truncate">
                <Search className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">Tìm màn hình, lệnh…</span>
              </span>
              <kbd className="shrink-0 rounded-md border border-border bg-card px-1.5 py-0.5 font-mono text-xs font-medium text-muted-foreground">
                {isMac ? "⌘K" : "Ctrl K"}
              </kbd>
            </button>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 md:hidden"
              onClick={() => setCmdOpen(true)}
              aria-label="Mở bảng lệnh nhanh"
              title="Bảng lệnh nhanh"
            >
              <Search className="h-4 w-4" />
            </Button>
            <ThemeSwitcher mode={themeMode} onChange={selectTheme} />
          </div>
        </header>

        <main
          className={cn(
            tab === "ask"
              ? "flex h-[calc(100vh-3.5rem)] w-full flex-col overflow-hidden"
              : "mx-auto w-full max-w-[1360px] flex-1 px-4 py-6 sm:px-6 lg:px-8",
          )}
        >
          {tab !== "ask" && currentNav && (
            <div className="mb-6 space-y-1">
              <h2 className="text-xl font-semibold tracking-tight text-foreground">{currentNav.label}</h2>
              <p className="text-sm text-muted-foreground">{currentNav.description}</p>
            </div>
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
        themeMode={themeMode}
        onSelectTheme={selectTheme}
      />
    </div>
  );
}

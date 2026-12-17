import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  BookOpen,
  Boxes,
  ChevronsUpDown,
  FileSearch,
  FlaskConical,
  HelpCircle,
  KeyRound,
  Keyboard,
  Laptop,
  LayoutDashboard,
  Lock,
  LogOut,
  Menu,
  MessageSquare,
  MessageSquarePlus,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  ScrollText,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Sun,
  UserCog,
  Users,
  Workflow,
} from "lucide-react";
import {
  api,
  auth,
  initializeAuth,
  LOGOUT_BROADCAST_KEY,
  logoutSession,
  subscribeSessionExpired,
} from "@/lib/api";
import {
  applyDensity,
  hasSeenOnboarding,
  markOnboardingSeen,
  readDefaultRoute,
  readDensity,
  saveDefaultRoute,
  saveDensity,
  type DefaultRoute,
  type DensityMode,
} from "@/lib/preferences";
import { queryKeys } from "@/lib/query";
import type { Profile, Tab } from "@/lib/types";
import { cn, errorMessage, formatRole } from "@/lib/utils";
import { BackgroundJobsTray } from "@/components/background-jobs-tray";
import { CommandMenu, type CommandItem, type ThemeMode } from "@/components/command-menu";
import { ErrorBoundary } from "@/components/error-boundary";
import { NetworkStatusBanner } from "@/components/network-banner";
import { NotificationCenter } from "@/components/notification-center";
import { OnboardingDialog } from "@/components/onboarding-dialog";
import { ProfileDialog, type ProfileDialogTab } from "@/components/profile-dialog";
import { ShortcutsDialog } from "@/components/shortcuts-dialog";
import { SupportFeedbackDialog } from "@/components/support-feedback-dialog";
import { UserAvatar } from "@/components/user-avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { Sheet } from "@/components/ui/sheet";
import { PageSkeleton } from "@/components/ui/skeleton";
import { SimpleTooltip } from "@/components/ui/tooltip";

const HomePage = lazy(() =>
  import("@/features/home/HomePage").then((m) => ({ default: m.HomePage })),
);
const AskWorkspace = lazy(() =>
  import("@/features/ask/AskWorkspace").then((m) => ({ default: m.AskWorkspace })),
);
const DocumentsPage = lazy(() =>
  import("@/features/documents/DocumentsPage").then((m) => ({ default: m.DocumentsPage })),
);
const AgentPage = lazy(() =>
  import("@/features/agent/AgentPage").then((m) => ({ default: m.AgentPage })),
);
const ApprovalsPage = lazy(() =>
  import("@/features/approvals/ApprovalsPage").then((m) => ({ default: m.ApprovalsPage })),
);
const EvalPage = lazy(() =>
  import("@/features/eval/EvalPage").then((m) => ({ default: m.EvalPage })),
);
const MembersPage = lazy(() =>
  import("@/features/members/MembersPage").then((m) => ({ default: m.MembersPage })),
);
const AuditPage = lazy(() =>
  import("@/features/audit/AuditPage").then((m) => ({ default: m.AuditPage })),
);
const AdminConsolePage = lazy(() =>
  import("@/features/admin/AdminConsolePage").then((m) => ({ default: m.AdminConsolePage })),
);

type NavGroup = "Không gian" | "Tri thức" | "Quy trình" | "Quản trị";

interface NavItem {
  id: Tab;
  path: string;
  label: string;
  description: string;
  group: NavGroup;
  icon: typeof MessageSquare;
}

const NAV_ITEMS: NavItem[] = [
  {
    id: "home",
    path: "/home",
    label: "Tổng quan",
    description: "Tình hình phê duyệt, yêu cầu đang xử lý, tài liệu và hội thoại gần đây.",
    group: "Không gian",
    icon: LayoutDashboard,
  },
  {
    id: "ask",
    path: "/ask",
    label: "Hỏi đáp & Tìm kiếm",
    description: "Tra cứu tài liệu có trích dẫn trong phạm vi quyền truy cập.",
    group: "Tri thức",
    icon: MessageSquare,
  },
  {
    id: "docs",
    path: "/docs",
    label: "Thư viện tài liệu",
    description: "Tải lên, quản lý phiên bản, metadata nghiệp vụ và phân quyền đọc.",
    group: "Tri thức",
    icon: BookOpen,
  },
  {
    id: "agent",
    path: "/requests",
    label: "Yêu cầu nghiệp vụ",
    description: "Khởi tạo quy trình tự động có kiểm soát và theo dõi phê duyệt.",
    group: "Quy trình",
    icon: Workflow,
  },
  {
    id: "approval",
    path: "/approvals",
    label: "Phê duyệt",
    description: "Xem xét và quyết định các đề xuất từ phòng ban của bạn.",
    group: "Quy trình",
    icon: ShieldCheck,
  },
  {
    id: "members",
    path: "/members",
    label: "Quản lý thành viên",
    description: "Thêm tài khoản nhân viên, phân phòng ban, vai trò và thu hồi quyền truy cập.",
    group: "Quản trị",
    icon: Users,
  },
  {
    id: "audit",
    path: "/audit",
    label: "Nhật ký kiểm toán",
    description: "Tra cứu tập trung mọi thao tác phê duyệt, thực thi quy trình và xuất CSV kiểm toán.",
    group: "Quản trị",
    icon: ScrollText,
  },
  {
    id: "admin",
    path: "/admin",
    label: "Quản trị hệ thống",
    description: "Phân tích mức độ sử dụng, sức khỏe dịch vụ, chính sách quy trình và thương hiệu tổ chức.",
    group: "Quản trị",
    icon: SlidersHorizontal,
  },
  {
    id: "eval",
    path: "/eval",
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
            <SimpleTooltip key={id} label={`Giao diện ${label}`}>
              <button
                type="button"
                aria-pressed={active}
                aria-label={`Giao diện ${label}`}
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
            </SimpleTooltip>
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
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [profile, setProfile] = useState<Profile | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const [collapsed, setCollapsed] = useState(() => {
    if (typeof window === "undefined") return false;
    return localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
  });
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const [supportOpen, setSupportOpen] = useState(false);
  const [profileDialog, setProfileDialog] = useState<{ open: boolean; tab: ProfileDialogTab }>({
    open: false,
    tab: "profile",
  });
  const [askResetSignal, setAskResetSignal] = useState(0);
  const [themeMode, setThemeMode] = useState<ThemeMode>(readInitialTheme);
  const [densityMode, setDensityMode] = useState<DensityMode>(readDensity);
  const [defaultRoute, setDefaultRoute] = useState<DefaultRoute>(readDefaultRoute);

  const isMac = useMemo(
    () =>
      typeof navigator !== "undefined" &&
      /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent),
    [],
  );

  const selectTheme = useCallback((next: ThemeMode) => {
    setThemeMode(next);
    localStorage.setItem(THEME_STORAGE_KEY, next);
    applyTheme(next);
  }, []);

  const selectDensity = useCallback((next: DensityMode) => {
    setDensityMode(next);
    saveDensity(next);
  }, []);

  const selectDefaultRoute = useCallback((next: DefaultRoute) => {
    setDefaultRoute(next);
    saveDefaultRoute(next);
  }, []);

  useEffect(() => {
    applyDensity(densityMode);
  }, [densityMode]);

  useEffect(() => {
    if (profile && !hasSeenOnboarding(profile.id)) {
      setOnboardingOpen(true);
    }
  }, [profile]);

  const closeOnboarding = useCallback(() => {
    if (profile) markOnboardingSeen(profile.id);
    setOnboardingOpen(false);
  }, [profile]);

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
          setProfile(account);
        }
      })
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setReady(true));
  }, []);

  useEffect(() => {
    const handleExpiry = (reason?: string) => {
      queryClient.clear();
      setProfile(null);
      setProfileDialog({ open: false, tab: "profile" });
      setError(reason || "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
    };
    const unsubscribe = subscribeSessionExpired(handleExpiry);
    const onStorage = (event: StorageEvent) => {
      if (event.key === LOGOUT_BROADCAST_KEY && event.newValue) {
        if (auth) auth.clearToken();
        handleExpiry("Bạn đã đăng xuất ở một tab khác. Vui lòng đăng nhập lại.");
      }
    };
    window.addEventListener("storage", onStorage);
    return () => {
      unsubscribe();
      window.removeEventListener("storage", onStorage);
    };
  }, [queryClient]);

  const canApprove = Boolean(
    profile?.features.agent && (profile.can_approve ?? profile.role === "manager"),
  );
  const canManageMembers = Boolean(profile && (profile.can_manage_members ?? profile.role === "admin"));
  const canViewAudit = Boolean(
    profile && (profile.can_view_audit ?? (profile.role === "admin" || profile.role === "operator")),
  );
  const canManageWorkspace = Boolean(
    profile && (profile.can_manage_workspace ?? profile.role === "admin"),
  );

  const { data: pendingApprovalsList = [] } = useQuery({
    queryKey: queryKeys.approvals("pending"),
    queryFn: () => api<unknown[]>("/v1/approvals?status=pending"),
    enabled: canApprove,
    refetchInterval: 10_000,
  });
  const pendingApprovals = pendingApprovalsList.length;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCmdOpen((prev) => !prev);
        return;
      }
      if (event.key === "?" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        const target = event.target as HTMLElement | null;
        if (
          target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.isContentEditable)
        ) {
          return;
        }
        event.preventDefault();
        setShortcutsOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const visibleNav = useMemo(() => {
    if (!profile) return [];
    return NAV_ITEMS.filter(
      (item) =>
        (item.id === "home"
          ? true
          : item.id === "members"
            ? canManageMembers
            : item.id === "audit"
              ? canViewAudit
              : item.id === "admin"
                ? canManageWorkspace
                : item.id === "agent" || item.id === "approval"
                  ? profile.features.agent
                  : profile.features.rag) &&
        (item.id !== "approval" || canApprove) &&
        (item.id !== "eval" || profile.role === "operator"),
    );
  }, [profile, canApprove, canManageMembers, canViewAudit, canManageWorkspace]);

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

  const currentNav = useMemo(() => {
    const matched = visibleNav.find(
      (item) => location.pathname === item.path || location.pathname.startsWith(`${item.path}/`),
    );
    return matched || visibleNav[0];
  }, [visibleNav, location.pathname]);

  const isAskRoute = currentNav?.id === "ask";
  const isHomeRoute = currentNav?.id === "home";
  const defaultPath = useMemo(() => {
    if (defaultRoute === "/ask" && profile?.features.rag) return "/ask";
    if (defaultRoute === "/docs" && profile?.features.rag) return "/docs";
    if (defaultRoute === "/requests" && profile?.features.agent) return "/requests";
    return "/home";
  }, [defaultRoute, profile]);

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
        active: currentNav?.id === item.id,
        onSelect: () => void navigate(item.path),
      };
    });
    if (profile?.features.rag) {
      navCommands.unshift({
        id: "new-chat",
        label: "Tạo phiên hỏi đáp mới",
        group: "Thao tác nhanh",
        icon: <Plus className="h-4 w-4" />,
        onSelect: () => {
          void navigate("/ask");
          setAskResetSignal((n) => n + 1);
        },
      });
    }
    navCommands.push(
      {
        id: "open-notifications",
        label: "Mở trung tâm thông báo",
        group: "Thao tác nhanh",
        icon: <Bell className="h-4 w-4" />,
        onSelect: () => setNotificationsOpen(true),
      },
      {
        id: "open-shortcuts",
        label: "Xem bảng phím tắt (?)",
        group: "Trợ giúp",
        icon: <Keyboard className="h-4 w-4" />,
        onSelect: () => setShortcutsOpen(true),
      },
      {
        id: "open-onboarding",
        label: "Xem lại hướng dẫn người mới",
        group: "Trợ giúp",
        icon: <Sparkles className="h-4 w-4" />,
        onSelect: () => setOnboardingOpen(true),
      },
      {
        id: "open-support",
        label: "Góp ý & Báo lỗi nhanh",
        group: "Trợ giúp",
        icon: <MessageSquarePlus className="h-4 w-4" />,
        onSelect: () => setSupportOpen(true),
      },
      {
        id: "profile-settings",
        label: "Hồ sơ & Cài đặt tài khoản",
        group: "Tài khoản",
        icon: <UserCog className="h-4 w-4" />,
        onSelect: () => setProfileDialog({ open: true, tab: "profile" }),
      },
    );
    return navCommands;
  }, [visibleNav, profile, currentNav, navigate]);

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
                  <strong className="block font-semibold text-white">
                    Trả lời kèm trích dẫn từng trang
                  </strong>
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
                  <strong className="block font-semibold text-white">
                    Phân quyền nghiêm ngặt theo ACL
                  </strong>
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
                  <strong className="block font-semibold text-white">
                    Quy trình nghiệp vụ có phê duyệt
                  </strong>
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
              {ready && auth?.authenticated ? (
                <div className="space-y-3">
                  <p className="rounded-lg bg-muted/60 p-3 text-xs leading-relaxed text-muted-foreground">
                    Tài khoản SSO của bạn chưa được cấp quyền truy cập Ragent hoặc đã bị khóa. Vui lòng liên hệ Quản trị viên / IT nội bộ để được kích hoạt.
                  </p>
                  <Button variant="outline" size="lg" className="w-full" onClick={() => void logoutSession()}>
                    <LogOut className="h-4 w-4" /> Đăng xuất tài khoản SSO
                  </Button>
                </div>
              ) : ready && auth ? (
                <Button size="lg" className="w-full" onClick={() => void auth.login()}>
                  Đăng nhập qua SSO <ArrowRight className="h-4 w-4" />
                </Button>
              ) : !ready ? (
                <div
                  role="status"
                  className="flex items-center justify-center gap-2 py-2.5 text-sm text-muted-foreground"
                >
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
  const email = typeof auth.tokenParsed?.email === "string" ? auth.tokenParsed.email : undefined;
  const displayName = profile.display_name || username;
  const roleDisplay = formatRole(profile.role);

  const renderNavList = (isMobile = false) => (
    <div className="flex h-full flex-col">
      {!isMobile && (
        <div
          className={cn(
            "flex h-14 items-center gap-2.5 border-b border-sidebar-border px-3.5",
            collapsed && "justify-center px-2",
          )}
        >
          <BrandMark size="sm" />
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <strong className="block truncate text-sm font-bold tracking-tight text-foreground">
                {profile.workspace?.brand_name || "Ragent"}
              </strong>
              {profile.workspace?.brand_tagline && (
                <span className="block truncate text-[11px] text-muted-foreground">
                  {profile.workspace.brand_tagline}
                </span>
              )}
            </div>
          )}
        </div>
      )}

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

            {group.items.map(({ id, path, label, icon: Icon }) => {
              const active = currentNav?.id === id;
              const badgeCount = id === "approval" ? pendingApprovals : 0;
              const navButton = (
                <button
                  type="button"
                  aria-current={active ? "page" : undefined}
                  onClick={() => {
                    void navigate(path);
                    setMobileMenuOpen(false);
                  }}
                  className={cn(
                    "relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors",
                    collapsed && !isMobile && "justify-center px-2",
                    active
                      ? "bg-primary-soft font-semibold text-primary-soft-foreground"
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
                  {(!collapsed || isMobile) && (
                    <span className="flex-1 truncate text-left">{label}</span>
                  )}
                  {(!collapsed || isMobile) && badgeCount > 0 && (
                    <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-warning/15 px-1.5 text-xs font-semibold text-warning">
                      {badgeCount > 99 ? "99+" : badgeCount}
                    </span>
                  )}
                </button>
              );

              return (
                <SimpleTooltip
                  key={id}
                  label={badgeCount > 0 ? `${label} (${badgeCount} chờ duyệt)` : label}
                  side="right"
                  disabled={!collapsed || isMobile}
                >
                  {navButton}
                </SimpleTooltip>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="border-t border-sidebar-border p-2.5">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label="Mở menu tài khoản"
              title={
                collapsed && !isMobile
                  ? `${displayName} · ${profile.department} · ${roleDisplay}`
                  : undefined
              }
              className={cn(
                "flex w-full cursor-pointer items-center gap-2.5 rounded-xl p-1.5 text-left transition-colors hover:bg-muted/90",
                collapsed && !isMobile && "justify-center",
              )}
            >
              <UserAvatar
                memberId={profile.id}
                name={displayName}
                hasAvatar={Boolean(profile.has_avatar)}
                avatarVersion={profile.avatar_version}
                size="sm"
              />
              {(!collapsed || isMobile) && (
                <>
                  <div className="min-w-0 flex-1">
                    <strong className="block truncate text-xs font-semibold text-foreground">
                      {displayName}
                    </strong>
                    <span className="block truncate text-xs text-muted-foreground">
                      {profile.job_title || `${profile.department} · ${roleDisplay}`}
                    </span>
                  </div>
                  <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                </>
              )}
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            side={collapsed && !isMobile ? "right" : "top"}
            align="start"
            className="w-56"
          >
            <DropdownMenuLabel className="font-normal">
              <p className="truncate text-xs font-semibold text-foreground">{displayName}</p>
              <p className="truncate text-xs text-muted-foreground">
                @{username} · {profile.department} · {roleDisplay}
              </p>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={() => {
                setMobileMenuOpen(false);
                setProfileDialog({ open: true, tab: "profile" });
              }}
            >
              <UserCog className="h-3.5 w-3.5 text-muted-foreground" />
              Hồ sơ & Ảnh đại diện
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => {
                setMobileMenuOpen(false);
                setProfileDialog({ open: true, tab: "security" });
              }}
            >
              <KeyRound className="h-3.5 w-3.5 text-muted-foreground" />
              Đổi mật khẩu &amp; Tùy chọn
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => {
                setMobileMenuOpen(false);
                setProfileDialog({ open: true, tab: "sessions" });
              }}
            >
              <Laptop className="h-3.5 w-3.5 text-muted-foreground" />
              Phiên đăng nhập &amp; Thiết bị
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onSelect={() => void logoutSession()}>
              <LogOut className="h-3.5 w-3.5" />
              Đăng xuất
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[70] focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-primary-foreground focus:shadow-pop"
      >
        Bỏ qua tới nội dung chính
      </a>
      {/* Desktop sidebar */}
      <aside
        className={cn(
          "sticky top-0 hidden h-screen shrink-0 border-r border-sidebar-border bg-sidebar transition-[width] duration-200 lg:block",
          collapsed ? "w-[68px]" : "w-60",
        )}
      >
        {renderNavList(false)}
      </aside>

      {/* Mobile drawer (Radix Sheet) */}
      <div className="lg:hidden">
        <Sheet
          open={mobileMenuOpen}
          onClose={() => setMobileMenuOpen(false)}
          title="Ragent"
          description="Điều hướng không gian làm việc"
          side="left"
          className="max-w-[270px] bg-sidebar"
        >
          <div className="-m-5 h-full">{renderNavList(true)}</div>
        </Sheet>
      </div>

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
            <SimpleTooltip label={collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}>
              <Button
                variant="ghost"
                size="icon"
                className="hidden h-8 w-8 lg:inline-flex"
                onClick={toggleSidebar}
                aria-label={collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}
              >
                {collapsed ? (
                  <PanelLeftOpen className="h-4 w-4" />
                ) : (
                  <PanelLeftClose className="h-4 w-4" />
                )}
              </Button>
            </SimpleTooltip>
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
            >
              <Search className="h-4 w-4" />
            </Button>
            <NotificationCenter
              open={notificationsOpen}
              onOpenChange={setNotificationsOpen}
            />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-9 w-9"
                  aria-label="Trợ giúp, phím tắt và góp ý"
                  title="Trợ giúp & Phím tắt (?)"
                >
                  <HelpCircle className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-52">
                <DropdownMenuLabel>Trợ giúp &amp; Phản hồi</DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => setShortcutsOpen(true)}>
                  <Keyboard className="h-3.5 w-3.5 text-muted-foreground" />
                  Bảng phím tắt (?)
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setOnboardingOpen(true)}>
                  <Sparkles className="h-3.5 w-3.5 text-muted-foreground" />
                  Hướng dẫn người mới
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => setSupportOpen(true)}>
                  <MessageSquarePlus className="h-3.5 w-3.5 text-muted-foreground" />
                  Góp ý &amp; Báo lỗi
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <ThemeSwitcher mode={themeMode} onChange={selectTheme} />
          </div>
        </header>

        <NetworkStatusBanner />

        {profile.workspace?.maintenance_notice && (
          <div
            role="status"
            className="flex items-center justify-center gap-2 border-b border-warning/30 bg-warning/12 px-4 py-2 text-xs font-medium text-warning"
          >
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>{profile.workspace.maintenance_notice}</span>
          </div>
        )}

        <main
          id="main-content"
          tabIndex={-1}
          className={cn(
            "focus:outline-none",
            isAskRoute
              ? "flex h-[calc(100vh-3.5rem)] w-full flex-col overflow-hidden"
              : "mx-auto w-full max-w-[1360px] flex-1 px-4 py-6 sm:px-6 lg:px-8",
          )}
        >
          {!isAskRoute && !isHomeRoute && currentNav && (
            <div className="mb-6 space-y-1">
              <h2 className="text-xl font-semibold tracking-tight text-foreground">
                {currentNav.label}
              </h2>
              <p className="text-sm text-muted-foreground">{currentNav.description}</p>
            </div>
          )}

          <ErrorBoundary resetKey={location.pathname}>
            <Suspense
              fallback={
                isAskRoute ? (
                  <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
                    <Spinner className="text-primary" /> Đang tải không gian hỏi đáp…
                  </div>
                ) : (
                  <PageSkeleton />
                )
              }
            >
              <Routes>
                <Route
                  path="/home"
                  element={
                    <HomePage
                      profile={profile}
                      onOpenNotifications={() => setNotificationsOpen(true)}
                    />
                  }
                />
                {profile.features.rag && (
                  <>
                    <Route path="/ask" element={<AskWorkspace resetSignal={askResetSignal} />} />
                    <Route
                      path="/ask/:conversationId"
                      element={<AskWorkspace resetSignal={askResetSignal} />}
                    />
                    <Route path="/docs" element={<DocumentsPage currentMemberId={profile.id} />} />
                  </>
                )}
                {profile.features.agent && (
                  <>
                    <Route path="/requests" element={<AgentPage profile={profile} />} />
                    <Route path="/requests/:runId" element={<AgentPage profile={profile} />} />
                    {canApprove && (
                      <Route path="/approvals" element={<ApprovalsPage profile={profile} />} />
                    )}
                  </>
                )}
                {canManageMembers && (
                  <Route path="/members" element={<MembersPage currentMemberId={profile.id} />} />
                )}
                {canViewAudit && <Route path="/audit" element={<AuditPage />} />}
                {canManageWorkspace && (
                  <Route
                    path="/admin"
                    element={<AdminConsolePage profile={profile} onProfileChange={setProfile} />}
                  />
                )}
                {profile.features.rag && profile.role === "operator" && (
                  <Route path="/eval" element={<EvalPage />} />
                )}
                <Route path="*" element={<Navigate to={defaultPath} replace />} />
              </Routes>
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      <BackgroundJobsTray />

      <CommandMenu
        open={cmdOpen}
        onClose={() => setCmdOpen(false)}
        items={commandItems}
        themeMode={themeMode}
        onSelectTheme={selectTheme}
      />

      <ProfileDialog
        open={profileDialog.open}
        initialTab={profileDialog.tab}
        onClose={() => setProfileDialog((prev) => ({ ...prev, open: false }))}
        profile={profile}
        username={username}
        email={email}
        themeMode={themeMode}
        onSelectTheme={selectTheme}
        densityMode={densityMode}
        onSelectDensity={selectDensity}
        defaultRoute={defaultRoute}
        onSelectDefaultRoute={selectDefaultRoute}
        onOpenOnboarding={() => setOnboardingOpen(true)}
        onOpenShortcuts={() => setShortcutsOpen(true)}
        onProfileChange={setProfile}
      />

      <OnboardingDialog
        open={onboardingOpen}
        profile={profile}
        onClose={closeOnboarding}
        onNavigate={(path) => void navigate(path)}
        onOpenProfile={() => setProfileDialog({ open: true, tab: "profile" })}
      />

      <ShortcutsDialog
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
        isMac={isMac}
      />

      <SupportFeedbackDialog
        open={supportOpen}
        pagePath={location.pathname}
        onClose={() => setSupportOpen(false)}
      />
    </div>
  );
}

import { useMemo, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Copy,
  Eye,
  EyeOff,
  KeyRound,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  Search,
  Shield,
  Sparkles,
  UserCheck,
  UserPlus,
  Users,
  UserX,
} from "lucide-react";
import { api, apiWithHeaders, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { ManagedMember } from "@/lib/types";
import { cn, errorMessage, formatRole } from "@/lib/utils";
import { UserAvatar } from "@/components/user-avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { TableSkeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";

const ROLE_OPTIONS = [
  { value: "employee", label: "Nhân viên" },
  { value: "manager", label: "Quản lý" },
  { value: "operator", label: "Vận hành" },
  { value: "admin", label: "Quản trị viên" },
] as const;

const COMMON_DEPARTMENTS = ["ops", "finance", "hr", "sales", "engineering", "legal"];

function generateTempPassword(length = 12): string {
  const upper = "ABCDEFGHJKLMNPQRSTUVWXYZ";
  const lower = "abcdefghijkmnopqrstuvwxyz";
  const digits = "23456789";
  const symbols = "@#$%&*";
  const all = upper + lower + digits + symbols;
  const pick = (pool: string) => pool[Math.floor(Math.random() * pool.length)];
  const chars = [pick(upper), pick(lower), pick(digits), pick(symbols)];
  while (chars.length < length) chars.push(pick(all));
  return chars.sort(() => Math.random() - 0.5).join("");
}

export function MembersPage({ currentMemberId }: { currentMemberId: string }) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "inactive" | "leaders">("all");
  const [deptFilter, setDeptFilter] = useState("all");
  const [roleFilter, setRoleFilter] = useState("all");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // Create modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState({
    display_name: "",
    username: "",
    email: "",
    department: "ops",
    role: "employee",
    password: "",
    temporary_password: true,
  });
  const [showCreatePwd, setShowCreatePwd] = useState(true);
  const [copiedPwd, setCopiedPwd] = useState(false);

  // Edit modal state
  const [editTarget, setEditTarget] = useState<ManagedMember | null>(null);
  const [editForm, setEditForm] = useState({
    display_name: "",
    department: "",
    role: "employee",
  });

  // Reset password modal state
  const [resetTarget, setResetTarget] = useState<ManagedMember | null>(null);
  const [resetPwd, setResetPwd] = useState("");
  const [resetTemporary, setResetTemporary] = useState(true);
  const [showResetPwd, setShowResetPwd] = useState(true);

  // Disable / Enable confirm dialog
  const [toggleTarget, setToggleTarget] = useState<ManagedMember | null>(null);

  const membersQuery = useQuery({
    queryKey: queryKeys.membersAdmin,
    queryFn: async () => {
      const { data, headers } = await apiWithHeaders<ManagedMember[]>(
        "/v1/members?include_inactive=true",
      );
      return {
        items: data,
        idpManaged: headers.get("X-Idp-Managed") !== "false",
      };
    },
  });

  const members = membersQuery.data?.items ?? [];
  const idpManaged = membersQuery.data?.idpManaged ?? true;
  const loading = membersQuery.isLoading;
  const queryError = membersQuery.error ? errorMessage(membersQuery.error) : "";

  const departments = useMemo(() => {
    const existing = members.map((m) => m.department).filter(Boolean);
    return Array.from(new Set(existing)).sort();
  }, [members]);

  const suggestedDepartments = useMemo(() => {
    return Array.from(new Set([...departments, ...COMMON_DEPARTMENTS])).sort();
  }, [departments]);

  const counts = useMemo(() => {
    const active = members.filter((m) => m.active).length;
    const inactive = members.length - active;
    const leaders = members.filter(
      (m) => m.active && (m.role === "manager" || m.role === "admin"),
    ).length;
    return { total: members.length, active, inactive, leaders };
  }, [members]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return members.filter((m) => {
      if (statusFilter === "active" && !m.active) return false;
      if (statusFilter === "inactive" && m.active) return false;
      if (statusFilter === "leaders" && !(m.active && (m.role === "manager" || m.role === "admin")))
        return false;
      if (deptFilter !== "all" && m.department !== deptFilter) return false;
      if (roleFilter !== "all" && m.role !== roleFilter) return false;
      if (!q) return true;
      return (
        (m.display_name || "").toLowerCase().includes(q) ||
        (m.username || "").toLowerCase().includes(q) ||
        (m.email || "").toLowerCase().includes(q) ||
        m.department.toLowerCase().includes(q) ||
        formatRole(m.role).toLowerCase().includes(q)
      );
    });
  }, [members, search, statusFilter, deptFilter, roleFilter]);

  async function invalidateAll() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.membersAdmin }),
      queryClient.invalidateQueries({ queryKey: queryKeys.directory }),
    ]);
  }

  function openCreateDialog() {
    setError("");
    setCreateForm({
      display_name: "",
      username: "",
      email: "",
      department: departments[0] || "ops",
      role: "employee",
      password: generateTempPassword(),
      temporary_password: true,
    });
    setShowCreatePwd(true);
    setCopiedPwd(false);
    setCreateOpen(true);
  }

  function openEditDialog(item: ManagedMember) {
    setError("");
    setEditTarget(item);
    setEditForm({
      display_name: item.display_name || "",
      department: item.department,
      role: item.role,
    });
  }

  function openResetDialog(item: ManagedMember) {
    setError("");
    setResetTarget(item);
    setResetPwd(generateTempPassword());
    setResetTemporary(true);
    setShowResetPwd(true);
  }

  async function copyText(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedPwd(true);
      toast.success(label);
      setTimeout(() => setCopiedPwd(false), 1800);
    } catch {
      toast.error("Không thể sao chép vào clipboard.");
    }
  }

  async function handleCreateSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const created = await api<ManagedMember>(
        "/v1/members",
        json("POST", {
          username: createForm.username.trim(),
          email: createForm.email.trim() || null,
          display_name: createForm.display_name.trim(),
          department: createForm.department.trim(),
          role: createForm.role,
          password: createForm.password,
          temporary_password: createForm.temporary_password,
        }),
      );
      setCreateOpen(false);
      await invalidateAll();
      toast.success(`Đã tạo tài khoản cho ${created.display_name || created.username}.`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleEditSubmit(event: FormEvent) {
    event.preventDefault();
    if (!editTarget) return;
    setBusy(true);
    setError("");
    try {
      await api<ManagedMember>(
        `/v1/members/${editTarget.id}`,
        json("PATCH", {
          display_name: editForm.display_name.trim(),
          department: editForm.department.trim(),
          role: editForm.role,
        }),
      );
      setEditTarget(null);
      await invalidateAll();
      toast.success("Đã cập nhật thông tin thành viên.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleActive() {
    if (!toggleTarget) return;
    setBusy(true);
    setError("");
    const nextActive = !toggleTarget.active;
    try {
      await api<ManagedMember>(
        `/v1/members/${toggleTarget.id}`,
        json("PATCH", { active: nextActive }),
      );
      setToggleTarget(null);
      await invalidateAll();
      toast.success(
        nextActive
          ? `Đã kích hoạt lại tài khoản ${toggleTarget.display_name || toggleTarget.username || ""}.`
          : `Đã khóa tài khoản ${toggleTarget.display_name || toggleTarget.username || ""} và thu hồi quyền truy cập.`,
      );
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleResetSubmit(event: FormEvent) {
    event.preventDefault();
    if (!resetTarget) return;
    setBusy(true);
    setError("");
    try {
      await api(
        `/v1/members/${resetTarget.id}/reset-password`,
        json("POST", { password: resetPwd, temporary: resetTemporary }),
      );
      setResetTarget(null);
      toast.success(
        `Đã đặt lại mật khẩu cho ${resetTarget.display_name || resetTarget.username || "thành viên"}.`,
      );
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  function renderActionMenu(item: ManagedMember) {
    const isSelf = item.id === currentMemberId;
    return (
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8 text-muted-foreground hover:text-foreground"
            aria-label={`Thao tác cho ${item.display_name || item.username || item.subject}`}
          >
            <MoreHorizontal className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={() => openEditDialog(item)}>
            <Pencil className="h-3.5 w-3.5 text-muted-foreground" />
            Chỉnh sửa thông tin
          </DropdownMenuItem>
          {idpManaged && (
            <DropdownMenuItem onSelect={() => openResetDialog(item)}>
              <KeyRound className="h-3.5 w-3.5 text-muted-foreground" />
              Đặt lại mật khẩu
            </DropdownMenuItem>
          )}
          <DropdownMenuSeparator />
          {item.active ? (
            <DropdownMenuItem
              variant="destructive"
              disabled={isSelf}
              onSelect={() => setToggleTarget(item)}
            >
              <UserX className="h-3.5 w-3.5" />
              {isSelf ? "Không thể tự khóa" : "Khóa tài khoản"}
            </DropdownMenuItem>
          ) : (
            <DropdownMenuItem onSelect={() => setToggleTarget(item)}>
              <UserCheck className="h-3.5 w-3.5 text-success" />
              Kích hoạt lại
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    );
  }

  return (
    <div className="space-y-5">
      {/* KPI strip */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <button
          type="button"
          onClick={() => setStatusFilter("all")}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-primary/40",
            statusFilter === "all" ? "border-primary ring-2 ring-primary/15" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Tổng thành viên</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-foreground">
              {counts.total}
            </p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary-soft text-primary-soft-foreground">
            <Users className="h-5 w-5" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => setStatusFilter(statusFilter === "active" ? "all" : "active")}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-success/50",
            statusFilter === "active" ? "border-success ring-2 ring-success/20" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Đang hoạt động</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-success">
              {counts.active}
            </p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-success/12 text-success">
            <UserCheck className="h-5 w-5" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => setStatusFilter(statusFilter === "inactive" ? "all" : "inactive")}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-danger/50",
            statusFilter === "inactive" ? "border-danger ring-2 ring-danger/20" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Đã khóa</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-danger">
              {counts.inactive}
            </p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-danger/12 text-danger">
            <UserX className="h-5 w-5" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => setStatusFilter(statusFilter === "leaders" ? "all" : "leaders")}
          className={cn(
            "flex cursor-pointer items-center justify-between rounded-xl border bg-card p-4 text-left shadow-xs transition-all hover:border-info/50",
            statusFilter === "leaders" ? "border-info ring-2 ring-info/20" : "border-border",
          )}
        >
          <div>
            <p className="text-xs font-medium text-muted-foreground">Quản lý & Quản trị</p>
            <p className="mt-1 text-2xl font-semibold tracking-tight text-info">
              {counts.leaders}
            </p>
          </div>
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-info/12 text-info">
            <Shield className="h-5 w-5" />
          </span>
        </button>
      </div>

      {!idpManaged && (
        <div className="rounded-xl border border-warning/30 bg-warning/10 px-4 py-3 text-xs text-warning">
          Chưa cấu hình Keycloak Admin API (`KEYCLOAK_ADMIN_URL`). Bạn vẫn có thể cập nhật phòng ban, vai trò và khóa/mở quyền trong Ragent, nhưng tính năng tạo tài khoản mới và đặt lại mật khẩu tạm đang bị tắt.
        </div>
      )}

      <ErrorAlert error={error || queryError} />

      <Card className="overflow-hidden">
        {/* Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
          <div className="relative min-w-[200px] flex-1 max-w-sm">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Tìm theo tên, tài khoản, email, phòng ban…"
              className="pl-9"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Lọc phòng ban"
              value={deptFilter}
              onChange={(e) => setDeptFilter(e.target.value)}
              className="w-36"
            >
              <option value="all">Tất cả phòng ban</option>
              {departments.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </Select>
            <Select
              aria-label="Lọc vai trò"
              value={roleFilter}
              onChange={(e) => setRoleFilter(e.target.value)}
              className="w-36"
            >
              <option value="all">Tất cả vai trò</option>
              {ROLE_OPTIONS.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </Select>
            <Button
              variant="outline"
              size="sm"
              disabled={membersQuery.isFetching}
              onClick={() => void invalidateAll()}
              title="Làm mới danh sách"
            >
              <RefreshCw className={cn("h-3.5 w-3.5", membersQuery.isFetching && "animate-spin")} />
              <span className="hidden sm:inline">Làm mới</span>
            </Button>
            <Button size="sm" disabled={!idpManaged} onClick={openCreateDialog}>
              <UserPlus className="h-4 w-4" /> Thêm thành viên
            </Button>
          </div>
        </div>

        {loading ? (
          <TableSkeleton rows={6} />
        ) : filtered.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Users className="h-5 w-5" />}
              title="Không có thành viên phù hợp"
              description="Thử thay đổi bộ lọc tìm kiếm hoặc thêm thành viên mới vào tổ chức."
            />
          </div>
        ) : (
          <>
            {/* Mobile cards */}
            <div className="divide-y divide-border md:hidden">
              {filtered.map((item) => {
                const name = item.display_name || item.username || item.subject;
                const isSelf = item.id === currentMemberId;
                return (
                  <div key={item.id} className="space-y-2.5 p-4">
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <UserAvatar
                          memberId={item.id}
                          name={name}
                          hasAvatar={Boolean(item.has_avatar)}
                          avatarVersion={item.avatar_version}
                          size="md"
                        />
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate text-sm font-semibold text-foreground">
                              {name}
                            </span>
                            {isSelf && <Badge variant="default">Bạn</Badge>}
                          </div>
                          <p className="truncate text-xs text-muted-foreground">
                            {item.job_title ? `${item.job_title} · ` : ""}
                            {item.username ? `@${item.username}` : item.subject.slice(0, 12)}
                            {item.email ? ` · ${item.email}` : ""}
                          </p>
                        </div>
                      </div>
                      {renderActionMenu(item)}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant="secondary">{item.department}</Badge>
                      <Badge variant={item.role === "admin" ? "default" : "outline"}>
                        {formatRole(item.role)}
                      </Badge>
                      <Badge variant={item.active ? "success" : "destructive"}>
                        {item.active ? "Hoạt động" : "Đã khóa"}
                      </Badge>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Desktop table */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-border bg-muted/40 text-xs font-medium text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3">Thành viên</th>
                    <th className="px-4 py-3">Phòng ban</th>
                    <th className="px-4 py-3">Vai trò</th>
                    <th className="px-4 py-3">Trạng thái</th>
                    <th className="px-4 py-3 text-right">Thao tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {filtered.map((item) => {
                    const name = item.display_name || item.username || item.subject;
                    const isSelf = item.id === currentMemberId;
                    return (
                      <tr
                        key={item.id}
                        className={cn(
                          "transition-colors hover:bg-muted/35",
                          !item.active && "opacity-70",
                        )}
                      >
                        <td className="px-4 py-3.5">
                          <div className="flex items-center gap-3">
                            <UserAvatar
                              memberId={item.id}
                              name={name}
                              hasAvatar={Boolean(item.has_avatar)}
                              avatarVersion={item.avatar_version}
                              size="md"
                            />
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span className="truncate font-medium text-foreground">{name}</span>
                                {isSelf && <Badge variant="default">Bạn</Badge>}
                              </div>
                              <p className="truncate text-xs text-muted-foreground">
                                {item.job_title ? `${item.job_title} · ` : ""}
                                {item.username ? `@${item.username}` : `sub:${item.subject.slice(0, 12)}…`}
                                {item.email ? ` · ${item.email}` : ""}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-4 py-3.5">
                          <Badge variant="secondary">{item.department}</Badge>
                        </td>
                        <td className="px-4 py-3.5">
                          <Badge variant={item.role === "admin" ? "default" : "outline"}>
                            {formatRole(item.role)}
                          </Badge>
                        </td>
                        <td className="px-4 py-3.5">
                          <Badge variant={item.active ? "success" : "destructive"}>
                            <span
                              className={cn(
                                "h-1.5 w-1.5 rounded-full",
                                item.active ? "bg-success" : "bg-danger",
                              )}
                            />
                            {item.active ? "Hoạt động" : "Đã khóa"}
                          </Badge>
                        </td>
                        <td className="px-4 py-3.5 text-right">{renderActionMenu(item)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>

      {/* Create Member Dialog */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
          <DialogTitle>Thêm thành viên mới</DialogTitle>
          <DialogDescription>
            Tự động tạo tài khoản SSO trên Keycloak và cấp quyền truy cập trong Ragent.
          </DialogDescription>

          <form onSubmit={handleCreateSubmit} className="mt-4 space-y-4">
            <label className="block space-y-1.5 text-sm font-medium">
              <span>Họ và tên</span>
              <Input
                required
                maxLength={120}
                placeholder="Nguyễn Văn An"
                value={createForm.display_name}
                onChange={(e) => setCreateForm({ ...createForm, display_name: e.target.value })}
              />
            </label>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block space-y-1.5 text-sm font-medium">
                <span>Tên đăng nhập</span>
                <Input
                  required
                  minLength={3}
                  maxLength={64}
                  pattern="[a-zA-Z0-9._-]{3,64}"
                  title="3–64 ký tự gồm chữ, số, dấu chấm, gạch ngang hoặc gạch dưới"
                  placeholder="nguyen.van.an"
                  value={createForm.username}
                  onChange={(e) => setCreateForm({ ...createForm, username: e.target.value })}
                />
              </label>
              <label className="block space-y-1.5 text-sm font-medium">
                <span>Email (tùy chọn)</span>
                <Input
                  type="email"
                  maxLength={255}
                  placeholder="an.nguyen@company.vn"
                  value={createForm.email}
                  onChange={(e) => setCreateForm({ ...createForm, email: e.target.value })}
                />
              </label>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="block space-y-1.5 text-sm font-medium">
                  <span>Phòng ban</span>
                  <Input
                    required
                    maxLength={100}
                    placeholder="ops, finance, hr…"
                    value={createForm.department}
                    onChange={(e) => setCreateForm({ ...createForm, department: e.target.value })}
                  />
                </label>
                <div className="flex flex-wrap gap-1">
                  {suggestedDepartments.slice(0, 6).map((dept) => (
                    <button
                      key={dept}
                      type="button"
                      onClick={() => setCreateForm({ ...createForm, department: dept })}
                      className={cn(
                        "cursor-pointer rounded-full border px-2 py-0.5 text-xs transition-colors",
                        createForm.department.toLowerCase() === dept
                          ? "border-primary bg-primary-soft text-primary-soft-foreground"
                          : "border-border bg-muted/40 text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {dept}
                    </button>
                  ))}
                </div>
              </div>

              <label className="block space-y-1.5 text-sm font-medium">
                <span>Vai trò</span>
                <Select
                  value={createForm.role}
                  onChange={(e) => setCreateForm({ ...createForm, role: e.target.value })}
                >
                  {ROLE_OPTIONS.map((r) => (
                    <option key={r.value} value={r.value}>
                      {r.label}
                    </option>
                  ))}
                </Select>
              </label>
            </div>

            <div className="space-y-2 rounded-xl border border-border bg-muted/35 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="create-member-password" className="text-sm font-medium">
                  Mật khẩu ban đầu
                </label>
                <div className="flex items-center gap-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => setCreateForm({ ...createForm, password: generateTempPassword() })}
                  >
                    <Sparkles className="h-3.5 w-3.5 text-primary" /> Tạo ngẫu nhiên
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    disabled={!createForm.password}
                    onClick={() =>
                      void copyText(
                        `Tài khoản: ${createForm.username}\nMật khẩu tạm: ${createForm.password}`,
                        "Đã sao chép thông tin đăng nhập tạm.",
                      )
                    }
                  >
                    {copiedPwd ? (
                      <Check className="h-3.5 w-3.5 text-success" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    Sao chép
                  </Button>
                </div>
              </div>
              <div className="relative">
                <Input
                  id="create-member-password"
                  required
                  minLength={8}
                  maxLength={128}
                  type={showCreatePwd ? "text" : "password"}
                  value={createForm.password}
                  onChange={(e) => setCreateForm({ ...createForm, password: e.target.value })}
                  className="pr-10 font-mono"
                />
                <button
                  type="button"
                  aria-label={showCreatePwd ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                  onClick={() => setShowCreatePwd((v) => !v)}
                  className="absolute right-2.5 top-2 cursor-pointer rounded p-0.5 text-muted-foreground hover:text-foreground"
                >
                  {showCreatePwd ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={createForm.temporary_password}
                  onChange={(e) =>
                    setCreateForm({ ...createForm, temporary_password: e.target.checked })
                  }
                  className="h-4 w-4 accent-primary"
                />
                <span>Bắt buộc nhân viên đổi mật khẩu ở lần đăng nhập đầu tiên</span>
              </label>
            </div>

            <ErrorAlert error={error} />

            <div className="flex justify-end gap-2 border-t border-border pt-4">
              <Button variant="outline" onClick={() => setCreateOpen(false)}>
                Hủy
              </Button>
              <Button type="submit" disabled={busy}>
                {busy && <Spinner />} Tạo tài khoản
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      {/* Edit Member Dialog */}
      <Dialog open={Boolean(editTarget)} onOpenChange={(open) => !open && setEditTarget(null)}>
        <DialogContent>
          <DialogTitle>Chỉnh sửa thành viên</DialogTitle>
          <DialogDescription>
            {editTarget
              ? `Cập nhật thông tin và phạm vi phòng ban cho ${editTarget.display_name || editTarget.username || "thành viên"}.`
              : ""}
          </DialogDescription>
          {editTarget && (
            <form onSubmit={handleEditSubmit} className="mt-4 space-y-4">
              <label className="block space-y-1.5 text-sm font-medium">
                <span>Họ và tên</span>
                <Input
                  required
                  maxLength={120}
                  value={editForm.display_name}
                  onChange={(e) => setEditForm({ ...editForm, display_name: e.target.value })}
                />
              </label>
              <label className="block space-y-1.5 text-sm font-medium">
                <span>Phòng ban</span>
                <Input
                  required
                  maxLength={100}
                  value={editForm.department}
                  onChange={(e) => setEditForm({ ...editForm, department: e.target.value })}
                />
              </label>
              <label className="block space-y-1.5 text-sm font-medium">
                <span>Vai trò</span>
                <Select
                  disabled={editTarget.id === currentMemberId}
                  value={editForm.role}
                  onChange={(e) => setEditForm({ ...editForm, role: e.target.value })}
                >
                  {ROLE_OPTIONS.map((r) => (
                    <option key={r.value} value={r.value}>
                      {r.label}
                    </option>
                  ))}
                </Select>
                {editTarget.id === currentMemberId && (
                  <p className="text-xs font-normal text-muted-foreground">
                    Không thể tự thay đổi vai trò quản trị viên của chính bạn.
                  </p>
                )}
              </label>
              <ErrorAlert error={error} />
              <div className="flex justify-end gap-2 pt-2">
                <Button variant="outline" onClick={() => setEditTarget(null)}>
                  Hủy
                </Button>
                <Button type="submit" disabled={busy}>
                  {busy && <Spinner />} Lưu thay đổi
                </Button>
              </div>
            </form>
          )}
        </DialogContent>
      </Dialog>

      {/* Reset Password Dialog */}
      <Dialog open={Boolean(resetTarget)} onOpenChange={(open) => !open && setResetTarget(null)}>
        <DialogContent>
          <DialogTitle>Đặt lại mật khẩu</DialogTitle>
          <DialogDescription>
            {resetTarget
              ? `Cấp mật khẩu mới trên Keycloak cho ${resetTarget.display_name || resetTarget.username || "thành viên"}.`
              : ""}
          </DialogDescription>
          {resetTarget && (
            <form onSubmit={handleResetSubmit} className="mt-4 space-y-4">
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label htmlFor="reset-member-password" className="text-sm font-medium">
                    Mật khẩu mới
                  </label>
                  <div className="flex items-center gap-1">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-xs"
                      onClick={() => setResetPwd(generateTempPassword())}
                    >
                      <Sparkles className="h-3.5 w-3.5 text-primary" /> Tạo ngẫu nhiên
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-xs"
                      disabled={!resetPwd}
                      onClick={() => void copyText(resetPwd, "Đã sao chép mật khẩu mới.")}
                    >
                      <Copy className="h-3.5 w-3.5" /> Sao chép
                    </Button>
                  </div>
                </div>
                <div className="relative">
                  <Input
                    id="reset-member-password"
                    required
                    minLength={8}
                    maxLength={128}
                    type={showResetPwd ? "text" : "password"}
                    value={resetPwd}
                    onChange={(e) => setResetPwd(e.target.value)}
                    className="pr-10 font-mono"
                  />
                  <button
                    type="button"
                    aria-label={showResetPwd ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                    onClick={() => setShowResetPwd((v) => !v)}
                    className="absolute right-2.5 top-2 cursor-pointer rounded p-0.5 text-muted-foreground hover:text-foreground"
                  >
                    {showResetPwd ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
                <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={resetTemporary}
                    onChange={(e) => setResetTemporary(e.target.checked)}
                    className="h-4 w-4 accent-primary"
                  />
                  <span>Yêu cầu đổi mật khẩu ở lần đăng nhập kế tiếp</span>
                </label>
              </div>
              <ErrorAlert error={error} />
              <div className="flex justify-end gap-2 pt-2">
                <Button variant="outline" onClick={() => setResetTarget(null)}>
                  Hủy
                </Button>
                <Button type="submit" disabled={busy}>
                  {busy && <Spinner />} Cập nhật mật khẩu
                </Button>
              </div>
            </form>
          )}
        </DialogContent>
      </Dialog>

      {/* Disable / Re-enable Confirm Dialog */}
      <ConfirmDialog
        open={Boolean(toggleTarget)}
        title={toggleTarget?.active ? "Khóa tài khoản thành viên?" : "Kích hoạt lại tài khoản?"}
        description={
          toggleTarget?.active
            ? `Tài khoản "${toggleTarget.display_name || toggleTarget.username}" sẽ bị đăng xuất khỏi Keycloak và mất quyền truy cập Ragent ngay lập tức.`
            : `Tài khoản "${toggleTarget?.display_name || toggleTarget?.username}" sẽ được mở khóa và có thể đăng nhập lại vào Ragent.`
        }
        confirmLabel={toggleTarget?.active ? "Khóa tài khoản" : "Kích hoạt lại"}
        destructive={Boolean(toggleTarget?.active)}
        busy={busy}
        onCancel={() => setToggleTarget(null)}
        onConfirm={() => void handleToggleActive()}
      />
    </div>
  );
}

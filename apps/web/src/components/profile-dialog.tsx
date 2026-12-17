import { useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Camera,
  Globe,
  KeyRound,
  Keyboard,
  Laptop,
  LayoutGrid,
  LogOut,
  Monitor,
  Moon,
  RefreshCw,
  Shield,
  Sparkles,
  Sun,
  Trash2,
  Upload,
  UserRound,
} from "lucide-react";
import { api, auth, json } from "@/lib/api";
import type { DefaultRoute, DensityMode } from "@/lib/preferences";
import { queryKeys } from "@/lib/query";
import type { Profile, UserSessionsResponse } from "@/lib/types";
import { cn, errorMessage, formatDateTime, formatRole } from "@/lib/utils";
import type { ThemeMode } from "@/components/command-menu";
import { UserAvatar } from "@/components/user-avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { ErrorAlert, Spinner } from "@/components/ui/empty";
import { Input, Select } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";

const MAX_AVATAR_BYTES = 2 * 1024 * 1024;
const ALLOWED_MIME = new Set(["image/png", "image/jpeg", "image/webp"]);

export type ProfileDialogTab = "profile" | "security" | "sessions";

export function ProfileDialog({
  open,
  initialTab = "profile",
  onClose,
  profile,
  username,
  email,
  themeMode,
  onSelectTheme,
  densityMode = "comfortable",
  onSelectDensity,
  defaultRoute = "/home",
  onSelectDefaultRoute,
  onOpenOnboarding,
  onOpenShortcuts,
  onProfileChange,
}: {
  open: boolean;
  initialTab?: ProfileDialogTab;
  onClose: () => void;
  profile: Profile;
  username: string;
  email?: string;
  themeMode: ThemeMode;
  onSelectTheme: (mode: ThemeMode) => void;
  densityMode?: DensityMode;
  onSelectDensity?: (mode: DensityMode) => void;
  defaultRoute?: DefaultRoute;
  onSelectDefaultRoute?: (route: DefaultRoute) => void;
  onOpenOnboarding?: () => void;
  onOpenShortcuts?: () => void;
  onProfileChange: (next: Profile) => void;
}) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [tab, setTab] = useState<ProfileDialogTab>(initialTab);
  const [displayName, setDisplayName] = useState(profile.display_name || username);
  const [jobTitle, setJobTitle] = useState(profile.job_title || "");
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [draggingAvatar, setDraggingAvatar] = useState(false);
  const [uploadingAvatar, setUploadingAvatar] = useState(false);
  const [savingProfile, setSavingProfile] = useState(false);
  const [error, setError] = useState("");

  const sessionsQuery = useQuery({
    queryKey: queryKeys.mySessions,
    queryFn: () => api<UserSessionsResponse>("/v1/me/sessions"),
    enabled: open && tab === "sessions",
  });

  const revokeSessionMutation = useMutation({
    mutationFn: (sessionId: string) =>
      api(`/v1/me/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Đã đăng xuất thiết bị khỏi hệ thống.");
      void queryClient.invalidateQueries({ queryKey: queryKeys.mySessions });
    },
    onError: (err) => toast.error(`Không thể đăng xuất phiên: ${errorMessage(err)}`),
  });

  const logoutOthersMutation = useMutation({
    mutationFn: () => api<{ revoked: number }>("/v1/me/sessions/logout-others", { method: "POST" }),
    onSuccess: (res) => {
      toast.success(
        res.revoked > 0
          ? `Đã đăng xuất ${res.revoked} phiên trên các thiết bị khác.`
          : "Không có phiên đăng nhập nào khác để đăng xuất.",
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.mySessions });
    },
    onError: (err) => toast.error(`Không thể đăng xuất thiết bị khác: ${errorMessage(err)}`),
  });

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
    setDisplayName(profile.display_name || username);
    setJobTitle(profile.job_title || "");
    setPreviewUrl(null);
    setError("");
  }, [open, initialTab, profile.display_name, profile.job_title, username]);

  async function handleAvatarFile(file: File) {
    setError("");
    if (!ALLOWED_MIME.has(file.type)) {
      setError("Chỉ hỗ trợ ảnh định dạng PNG, JPEG hoặc WebP.");
      return;
    }
    if (file.size > MAX_AVATAR_BYTES) {
      setError("Ảnh đại diện không được vượt quá 2 MB.");
      return;
    }

    const reader = new FileReader();
    reader.onloadend = () => setPreviewUrl(String(reader.result || ""));
    reader.readAsDataURL(file);

    setUploadingAvatar(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await api<{ has_avatar: boolean; avatar_version: string | null }>(
        "/v1/me/avatar",
        { method: "PUT", body: form },
      );
      onProfileChange({
        ...profile,
        has_avatar: res.has_avatar,
        avatar_version: res.avatar_version,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["member-avatar", profile.id] }),
        queryClient.invalidateQueries({ queryKey: queryKeys.membersAdmin }),
        queryClient.invalidateQueries({ queryKey: queryKeys.directory }),
      ]);
      setPreviewUrl(null);
      toast.success("Đã cập nhật ảnh đại diện.");
    } catch (caught) {
      setPreviewUrl(null);
      setError(errorMessage(caught));
    } finally {
      setUploadingAvatar(false);
    }
  }

  async function handleRemoveAvatar() {
    setUploadingAvatar(true);
    setError("");
    try {
      await api("/v1/me/avatar", { method: "DELETE" });
      onProfileChange({
        ...profile,
        has_avatar: false,
        avatar_version: null,
      });
      setPreviewUrl(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["member-avatar", profile.id] }),
        queryClient.invalidateQueries({ queryKey: queryKeys.membersAdmin }),
        queryClient.invalidateQueries({ queryKey: queryKeys.directory }),
      ]);
      toast.info("Đã xóa ảnh đại diện.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setUploadingAvatar(false);
    }
  }

  async function handleSaveProfile(event: FormEvent) {
    event.preventDefault();
    const trimmedName = displayName.trim();
    if (!trimmedName) {
      setError("Tên hiển thị không được để trống.");
      return;
    }
    setSavingProfile(true);
    setError("");
    try {
      const updated = await api<Profile>(
        "/v1/me",
        json("PATCH", {
          display_name: trimmedName,
          job_title: jobTitle.trim() || null,
        }),
      );
      onProfileChange(updated);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.membersAdmin }),
        queryClient.invalidateQueries({ queryKey: queryKeys.directory }),
      ]);
      toast.success("Đã lưu thông tin hồ sơ.");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setSavingProfile(false);
    }
  }

  function handleAvatarDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDraggingAvatar(false);
    const file = event.dataTransfer.files?.[0];
    if (file && !uploadingAvatar) {
      void handleAvatarFile(file);
    }
  }

  const effectiveName = displayName.trim() || profile.display_name || username;

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogTitle>Tài khoản của tôi</DialogTitle>
        <DialogDescription>
          Tùy chỉnh ảnh đại diện, tên hiển thị, bảo mật mật khẩu và chế độ giao diện.
        </DialogDescription>

        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as ProfileDialogTab)}
          className="mt-4 space-y-4"
        >
          <TabsList className="w-full justify-start">
            <TabsTrigger value="profile" className="flex-1">
              <UserRound className="h-3.5 w-3.5" /> Hồ sơ
            </TabsTrigger>
            <TabsTrigger value="security" className="flex-1">
              <Shield className="h-3.5 w-3.5" /> Tùy chọn
            </TabsTrigger>
            <TabsTrigger value="sessions" className="flex-1">
              <Laptop className="h-3.5 w-3.5" /> Phiên thiết bị
            </TabsTrigger>
          </TabsList>

          {/* Tab 1: Profile & Avatar */}
          <TabsContent value="profile" className="space-y-4">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="sr-only"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void handleAvatarFile(file);
                e.target.value = "";
              }}
            />

            {/* Avatar upload box */}
            <div
              onDragOver={(e) => {
                if (e.dataTransfer.types.includes("Files")) {
                  e.preventDefault();
                  setDraggingAvatar(true);
                }
              }}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                  setDraggingAvatar(false);
                }
              }}
              onDrop={handleAvatarDrop}
              className={cn(
                "flex flex-col items-center gap-4 rounded-xl border p-4 transition-colors sm:flex-row",
                draggingAvatar
                  ? "border-primary bg-primary-soft/50"
                  : "border-border bg-muted/30",
              )}
            >
              <button
                type="button"
                disabled={uploadingAvatar}
                onClick={() => fileInputRef.current?.click()}
                aria-label="Chọn ảnh đại diện mới"
                className="group relative cursor-pointer rounded-full focus-visible:outline-2 focus-visible:outline-ring"
              >
                <UserAvatar
                  memberId={profile.id}
                  name={effectiveName}
                  hasAvatar={Boolean(profile.has_avatar)}
                  avatarVersion={profile.avatar_version}
                  previewUrl={previewUrl}
                  size="xl"
                />
                <span className="absolute inset-0 flex items-center justify-center rounded-full bg-black/45 text-white opacity-0 transition-opacity group-hover:opacity-100">
                  {uploadingAvatar ? <Spinner className="h-5 w-5" /> : <Camera className="h-5 w-5" />}
                </span>
              </button>

              <div className="min-w-0 flex-1 space-y-2 text-center sm:text-left">
                <div>
                  <p className="text-sm font-semibold text-foreground">Ảnh đại diện</p>
                  <p className="text-xs text-muted-foreground">
                    PNG, JPG hoặc WebP (tối đa 2 MB). Tự động cắt vuông và nén tối ưu.
                  </p>
                </div>
                <div className="flex flex-wrap justify-center gap-2 sm:justify-start">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={uploadingAvatar}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {uploadingAvatar ? <Spinner className="h-3.5 w-3.5" /> : <Upload className="h-3.5 w-3.5" />}
                    Đổi ảnh
                  </Button>
                  {profile.has_avatar && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={uploadingAvatar}
                      className="text-danger hover:bg-danger/10 hover:text-danger"
                      onClick={() => void handleRemoveAvatar()}
                    >
                      <Trash2 className="h-3.5 w-3.5" /> Xóa ảnh
                    </Button>
                  )}
                </div>
              </div>
            </div>

            <form onSubmit={handleSaveProfile} className="space-y-4">
              <label className="block space-y-1.5 text-sm font-medium">
                <span>Tên hiển thị</span>
                <Input
                  required
                  maxLength={120}
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="Nhập họ tên hiển thị của bạn…"
                />
              </label>

              <label className="block space-y-1.5 text-sm font-medium">
                <span>Chức danh (tùy chọn)</span>
                <Input
                  maxLength={120}
                  value={jobTitle}
                  onChange={(e) => setJobTitle(e.target.value)}
                  placeholder="Ví dụ: Kỹ sư phần mềm, Trưởng phòng Vận hành…"
                />
              </label>

              {/* Read-only organization metadata */}
              <div className="space-y-2 rounded-xl border border-border bg-muted/25 p-3.5 text-xs">
                <p className="font-medium text-muted-foreground">
                  Thông tin tổ chức (do Quản trị viên quản lý)
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <div>
                    <span className="text-muted-foreground">Tên đăng nhập:</span>{" "}
                    <strong className="font-mono text-foreground">@{username}</strong>
                  </div>
                  {email && (
                    <div className="truncate">
                      <span className="text-muted-foreground">Email:</span>{" "}
                      <strong className="text-foreground">{email}</strong>
                    </div>
                  )}
                  <div className="flex items-center gap-1.5">
                    <span className="text-muted-foreground">Phòng ban:</span>
                    <Badge variant="secondary">{profile.department}</Badge>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-muted-foreground">Vai trò:</span>
                    <Badge variant="outline">{formatRole(profile.role)}</Badge>
                  </div>
                </div>
              </div>

              <ErrorAlert error={error} />

              <div className="flex justify-end gap-2 border-t border-border pt-4">
                <Button variant="outline" onClick={onClose}>
                  Đóng
                </Button>
                <Button type="submit" disabled={savingProfile || uploadingAvatar}>
                  {savingProfile && <Spinner />} Lưu thay đổi
                </Button>
              </div>
            </form>
          </TabsContent>

          {/* Tab 2: Security & Theme */}
          <TabsContent value="security" className="space-y-4">
            <div className="space-y-3 rounded-xl border border-border bg-muted/25 p-4">
              <div className="flex items-start gap-3">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary-soft text-primary-soft-foreground">
                  <KeyRound className="h-4 w-4" />
                </span>
                <div className="min-w-0 flex-1 space-y-1">
                  <h3 className="text-sm font-semibold text-foreground">Đổi mật khẩu đăng nhập</h3>
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    Mật khẩu được quản lý tập trung qua hệ thống SSO (Keycloak). Bạn sẽ được chuyển tới trang xác thực an toàn để đổi mật khẩu và tự động quay lại Ragent.
                  </p>
                </div>
              </div>
              <div className="flex justify-end">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => void auth.login({ action: "UPDATE_PASSWORD" })}
                >
                  <KeyRound className="h-4 w-4" /> Đổi mật khẩu qua SSO
                </Button>
              </div>
            </div>

            <div className="space-y-2.5">
              <span className="block text-sm font-medium text-foreground">Chế độ giao diện</span>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: "light", label: "Sáng", icon: Sun },
                    { id: "system", label: "Hệ thống", icon: Monitor },
                    { id: "dark", label: "Tối", icon: Moon },
                  ] as const
                ).map(({ id, label, icon: Icon }) => {
                  const active = themeMode === id;
                  return (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => onSelectTheme(id)}
                      className={cn(
                        "flex cursor-pointer flex-col items-center gap-2 rounded-xl border p-3 text-xs font-medium transition-colors",
                        active
                          ? "border-primary bg-primary-soft text-primary-soft-foreground"
                          : "border-border bg-card text-muted-foreground hover:border-primary/40 hover:text-foreground",
                      )}
                    >
                      <Icon className="h-4 w-4" />
                      <span>{label}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            {onSelectDensity && (
              <div className="space-y-2">
                <span className="block text-sm font-medium text-foreground">Mật độ hiển thị</span>
                <div className="grid grid-cols-2 gap-2">
                  {(
                    [
                      {
                        id: "comfortable",
                        label: "Thoải mái",
                        hint: "Khoảng cách rộng, dễ đọc",
                      },
                      {
                        id: "compact",
                        label: "Gọn gàng",
                        hint: "Hiển thị nhiều dữ liệu hơn",
                      },
                    ] as const
                  ).map(({ id, label, hint }) => {
                    const active = densityMode === id;
                    return (
                      <button
                        key={id}
                        type="button"
                        aria-pressed={active}
                        onClick={() => onSelectDensity(id)}
                        className={cn(
                          "flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-left transition-colors",
                          active
                            ? "border-primary bg-primary-soft text-primary-soft-foreground"
                            : "border-border bg-card text-muted-foreground hover:border-primary/40 hover:text-foreground",
                        )}
                      >
                        <LayoutGrid className="mt-0.5 h-4 w-4 shrink-0" />
                        <span className="min-w-0">
                          <strong className="block text-xs font-semibold text-foreground">
                            {label}
                          </strong>
                          <span className="block text-[11px] text-muted-foreground">{hint}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {onSelectDefaultRoute && (
              <div className="space-y-1.5">
                <label
                  htmlFor="pref-default-route"
                  className="block text-sm font-medium text-foreground"
                >
                  Trang mở mặc định
                </label>
                <Select
                  id="pref-default-route"
                  value={defaultRoute}
                  onChange={(e) => onSelectDefaultRoute(e.target.value as DefaultRoute)}
                >
                  <option value="/home">Tổng quan công việc</option>
                  {profile.features.rag && <option value="/ask">Hỏi đáp &amp; Tìm kiếm</option>}
                  {profile.features.rag && <option value="/docs">Thư viện tài liệu</option>}
                  {profile.features.agent && <option value="/requests">Yêu cầu nghiệp vụ</option>}
                </Select>
              </div>
            )}

            {(onOpenOnboarding || onOpenShortcuts) && (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                {onOpenOnboarding && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="gap-1.5 text-xs"
                    onClick={() => {
                      onClose();
                      onOpenOnboarding();
                    }}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Xem lại hướng dẫn người mới
                  </Button>
                )}
                {onOpenShortcuts && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="gap-1.5 text-xs"
                    onClick={() => {
                      onClose();
                      onOpenShortcuts();
                    }}
                  >
                    <Keyboard className="h-3.5 w-3.5" />
                    Bảng phím tắt (?)
                  </Button>
                )}
              </div>
            )}

            <div className="flex justify-end border-t border-border pt-4">
              <Button variant="outline" onClick={onClose}>
                Đóng
              </Button>
            </div>
          </TabsContent>

          {/* Tab 3: Active Sessions */}
          <TabsContent value="sessions" className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-foreground">
                  Thiết bị &amp; Phiên đang đăng nhập
                </h3>
                <p className="text-xs text-muted-foreground">
                  Kiểm tra các phiên SSO đang hoạt động và đăng xuất từ xa khỏi thiết bị lạ.
                </p>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-8 w-8"
                onClick={() => void sessionsQuery.refetch()}
                disabled={sessionsQuery.isFetching}
                aria-label="Làm mới danh sách phiên"
              >
                <RefreshCw
                  className={cn("h-3.5 w-3.5", sessionsQuery.isFetching && "animate-spin")}
                />
              </Button>
            </div>

            <ErrorAlert
              error={sessionsQuery.error ? errorMessage(sessionsQuery.error) : ""}
            />

            {sessionsQuery.isLoading ? (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
                <Spinner /> Đang tải phiên đăng nhập…
              </div>
            ) : !sessionsQuery.data?.enabled ? (
              <div className="rounded-xl border border-border bg-muted/30 p-4 text-xs text-muted-foreground">
                Quản lý phiên đa thiết bị cần bật kết nối Keycloak Admin API trên máy chủ.
              </div>
            ) : sessionsQuery.data.items.length === 0 ? (
              <div className="rounded-xl border border-border bg-muted/30 p-4 text-xs text-muted-foreground">
                Không tìm thấy phiên hoạt động nào trên máy chủ xác thực.
              </div>
            ) : (
              <div className="space-y-2">
                {sessionsQuery.data.items.map((session) => (
                  <div
                    key={session.id}
                    className={cn(
                      "flex items-start justify-between gap-3 rounded-xl border p-3 text-xs",
                      session.is_current
                        ? "border-primary/30 bg-primary-soft/40"
                        : "border-border bg-card",
                    )}
                  >
                    <div className="flex min-w-0 items-start gap-2.5">
                      <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-muted text-foreground">
                        <Globe className="h-4 w-4" />
                      </span>
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-foreground">
                            {session.ip_address || "Thiết bị SSO"}
                          </span>
                          {session.is_current && <Badge variant="success">Thiết bị hiện tại</Badge>}
                          {session.clients.map((client) => (
                            <Badge key={client} variant="secondary">
                              {client}
                            </Badge>
                          ))}
                        </div>
                        <p className="text-[11px] text-muted-foreground">
                          Đăng nhập: {formatDateTime(session.started_at)}
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          Hoạt động gần nhất: {formatDateTime(session.last_access_at)}
                        </p>
                      </div>
                    </div>

                    {!session.is_current && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 shrink-0 gap-1 px-2 text-xs text-danger hover:bg-danger/10 hover:text-danger"
                        disabled={revokeSessionMutation.isPending}
                        onClick={() => revokeSessionMutation.mutate(session.id)}
                      >
                        <LogOut className="h-3 w-3" />
                        Đăng xuất
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
              {sessionsQuery.data?.enabled &&
              sessionsQuery.data.items.some((s) => !s.is_current) ? (
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  className="gap-1.5 text-xs"
                  disabled={logoutOthersMutation.isPending}
                  onClick={() => logoutOthersMutation.mutate()}
                >
                  {logoutOthersMutation.isPending ? (
                    <Spinner className="h-3.5 w-3.5" />
                  ) : (
                    <LogOut className="h-3.5 w-3.5" />
                  )}
                  Đăng xuất tất cả thiết bị khác
                </Button>
              ) : (
                <span />
              )}
              <Button variant="outline" onClick={onClose}>
                Đóng
              </Button>
            </div>
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

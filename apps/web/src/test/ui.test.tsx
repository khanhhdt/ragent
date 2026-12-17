import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { BackgroundJobsTray } from "@/components/background-jobs-tray";
import { CommandMenu } from "@/components/command-menu";
import { ErrorBoundary } from "@/components/error-boundary";
import { MarkdownContent } from "@/components/markdown";
import { NotificationCenter } from "@/components/notification-center";
import { OnboardingDialog } from "@/components/onboarding-dialog";
import { ProfileDialog } from "@/components/profile-dialog";
import { ShortcutsDialog } from "@/components/shortcuts-dialog";
import { SupportFeedbackDialog } from "@/components/support-feedback-dialog";
import { ToastProvider } from "@/components/ui/toast";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AdminConsolePage } from "@/features/admin/AdminConsolePage";
import { ApprovalsPage } from "@/features/approvals/ApprovalsPage";
import { HistoryPanel } from "@/features/ask/HistoryPanel";
import { AuditPage } from "@/features/audit/AuditPage";
import { DocumentSheets } from "@/features/documents/DocumentSheets";
import { HomePage } from "@/features/home/HomePage";
import { MembersPage } from "@/features/members/MembersPage";
import type {
  Citation,
  ConversationSummary,
  DocumentRow,
  HomeSummary,
  ManagedMember,
  Profile,
  Run,
} from "@/lib/types";
import {
  formatDocumentCategory,
  formatRelevance,
  formatRole,
  formatWorkflow,
  getInitials,
} from "@/lib/utils";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: vi.fn(),
    apiWithHeaders: vi.fn(),
  };
});

import { api, apiWithHeaders, parseOidcProviderConfig } from "@/lib/api";

function renderWithProviders(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <ToastProvider>{ui}</ToastProvider>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("OIDC provider config parser", () => {
  it("preserves empty issuer when nginx returns leading newline + clientId", () => {
    expect(parseOidcProviderConfig("\nragent-web", "ragent-web")).toEqual({
      issuer: "",
      clientId: "ragent-web",
    });
    expect(parseOidcProviderConfig("https://idp.example/realms/corp\ncustom-client", "ragent-web")).toEqual({
      issuer: "https://idp.example/realms/corp",
      clientId: "custom-client",
    });
    expect(parseOidcProviderConfig("<!doctype html><html></html>", "ragent-web")).toEqual({
      issuer: "",
      clientId: "ragent-web",
    });
  });
});

describe("Vietnamese label formatters & utils", () => {
  it("formats roles, categories, workflows and user initials cleanly", () => {
    expect(formatRole("manager")).toBe("Quản lý");
    expect(formatRole("operator")).toBe("Vận hành");
    expect(formatDocumentCategory("finance")).toBe("Tài chính");
    expect(formatDocumentCategory("policy")).toBe("Chính sách");
    expect(formatWorkflow("purchase")).toBe("Đề xuất mua hàng");
    expect(formatWorkflow("expense-claim")).toBe("Hoàn ứng / Chi phí");
    expect(getInitials("nguyen.van.an")).toBe("NA");
    expect(getInitials("admin")).toBe("AD");
    expect(formatRelevance(2)).toBe("88%");
  });
});

describe("MarkdownContent", () => {
  const citations: Citation[] = [
    {
      title: "Chính sách hoàn ứng 2026.pdf",
      page: 4,
      quote: "Hạn mức tiếp khách tối đa 2 triệu đồng.",
      url: "/v1/documents/1/versions/1/content",
      chunk_id: "c1",
    },
    {
      title: "Quy trình công tác.pdf",
      page: 2,
      quote: "Cần hóa đơn VAT hợp lệ.",
      url: "/v1/documents/2/versions/1/content",
      chunk_id: "c2",
    },
  ];

  it("renders inline citations [1, 2] as interactive buttons and triggers onSelectCitation", () => {
    const onSelect = vi.fn();
    renderWithProviders(
      <MarkdownContent
        content={"Hạn mức là 2 triệu [1, 2] và không áp dụng trong code `arr[1]`."}
        citations={citations}
        onSelectCitation={onSelect}
      />,
    );

    const cite1 = screen.getByRole("button", { name: "1" });
    const cite2 = screen.getByRole("button", { name: "2" });
    expect(cite1).toBeInTheDocument();
    expect(cite2).toBeInTheDocument();

    // Inline code `arr[1]` must remain untouched
    expect(screen.getByText("arr[1]")).toBeInTheDocument();

    fireEvent.click(cite2);
    expect(onSelect).toHaveBeenCalledWith(citations[1]);
  });

  it("renders code blocks with language header and copy button", () => {
    renderWithProviders(
      <MarkdownContent content={"```ts\nconst limit = 2000000;\n```"} />,
    );
    expect(screen.getByText("ts")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sao chép/i })).toBeInTheDocument();
  });
});

describe("CommandMenu", () => {
  it("filters commands and switches between 3 theme modes", () => {
    const onSelectTheme = vi.fn();
    const onClose = vi.fn();
    renderWithProviders(
      <CommandMenu
        open
        onClose={onClose}
        items={[
          {
            id: "nav-docs",
            label: "Thư viện tài liệu",
            group: "Điều hướng",
            icon: <span />,
            onSelect: vi.fn(),
          },
        ]}
        themeMode="system"
        onSelectTheme={onSelectTheme}
      />,
    );

    expect(screen.getByText("Thư viện tài liệu")).toBeInTheDocument();
    expect(screen.getByText("Giao diện theo hệ thống")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/Tìm màn hình/i), {
      target: { value: "Tối" },
    });
    expect(screen.queryByText("Thư viện tài liệu")).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("Giao diện Tối"));
    expect(onSelectTheme).toHaveBeenCalledWith("dark");
    expect(onClose).toHaveBeenCalled();
  });
});

describe("ErrorBoundary", () => {
  it("catches render errors and displays Vietnamese fallback UI", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    function Boom(): React.ReactElement {
      throw new Error("Chunk load failed");
    }

    renderWithProviders(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>,
    );

    expect(screen.getByText("Không thể hiển thị màn hình này")).toBeInTheDocument();
    expect(screen.getByText("Chunk load failed")).toBeInTheDocument();
    spy.mockRestore();
  });
});

describe("ApprovalsPage", () => {
  it("renders SLA countdown and enforces mandatory reason before rejecting", async () => {
    const futureIso = new Date(Date.now() + 2 * 3600_000).toISOString();
    const mockRuns: Run[] = [
      {
        id: "run-1",
        workflow_id: "expense-claim",
        status: "pending_approval",
        request: "Hoàn ứng 1,5 triệu tiếp khách đối tác",
        created_at: new Date().toISOString(),
        proposal: null,
        result: null,
        requester: { id: "u1", display_name: "Nguyễn An", department: "sales" },
        approval: {
          id: "apr-1",
          decision: null,
          proposal_hash: "hash-123",
          expires_at: futureIso,
        },
      },
    ];

    const mockManagerProfile: Profile = {
      id: "m-linh",
      tenant_id: "t-alpha",
      role: "manager",
      department: "sales",
      display_name: "Linh Manager",
      can_approve: true,
      model: "fake",
      features: { rag: true, agent: true },
    };

    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path === "/v1/agent/delegations") return [];
      return mockRuns;
    });

    renderWithProviders(<ApprovalsPage profile={mockManagerProfile} />);

    await waitFor(() => {
      expect(screen.getAllByText("Hoàn ứng 1,5 triệu tiếp khách đối tác").length).toBeGreaterThan(0);
    });

    // SLA countdown badge visible
    expect(screen.getByText(/Còn 1g|Còn 2g/)).toBeInTheDocument();

    // Clicking "Từ chối" opens confirmation dialog instead of calling API immediately
    fireEvent.click(screen.getByRole("button", { name: /Từ chối/i }));
    expect(screen.getByText("Xác nhận từ chối yêu cầu?")).toBeInTheDocument();

    // Confirming with empty reason shows toast error and does NOT call decision API
    const callsBefore = vi.mocked(api).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận từ chối" }));
    expect(
      await screen.findByText("Vui lòng nhập lý do trước khi xác nhận."),
    ).toBeInTheDocument();
    expect(vi.mocked(api).mock.calls.length).toBe(callsBefore);

    // Filling reason and confirming calls decision API
    fireEvent.change(screen.getByLabelText(/Lý do/i), {
      target: { value: "Thiếu hóa đơn VAT" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận từ chối" }));

    await waitFor(() => {
      expect(vi.mocked(api)).toHaveBeenCalledWith(
        "/v1/approvals/apr-1/decision",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining("Thiếu hóa đơn VAT"),
        }),
      );
    });
  });
});

describe("HistoryPanel", () => {
  it("groups conversations into Vietnamese time buckets", () => {
    const now = Date.now();
    const items: ConversationSummary[] = [
      { id: "1", title: "Chính sách nghỉ phép", message_count: 3, updated_at: new Date(now).toISOString() },
      {
        id: "2",
        title: "Quy trình hoàn ứng",
        message_count: 2,
        updated_at: new Date(now - 86_400_000).toISOString(),
      },
      {
        id: "3",
        title: "Hợp đồng cũ",
        message_count: 5,
        updated_at: new Date(now - 14 * 86_400_000).toISOString(),
      },
    ];

    renderWithProviders(
      <HistoryPanel
        conversations={items}
        activeConversationId="1"
        search=""
        onSearchChange={vi.fn()}
        loading={false}
        onNew={vi.fn()}
        onSelect={vi.fn()}
        onRequestDelete={vi.fn()}
      />,
    );

    expect(screen.getByText("Hôm nay")).toBeInTheDocument();
    expect(screen.getByText("Hôm qua")).toBeInTheDocument();
    expect(screen.getByText("Trước đó")).toBeInTheDocument();
  });
});

describe("DocumentSheets", () => {
  it("renders unified 3-tab drawer and interactive TagChipInput", () => {
    const mockDoc: DocumentRow = {
      id: "doc-1",
      title: "Chính sách 2026.pdf",
      status: "ready",
      media_type: "application/pdf",
      category: "policy",
      tags: ["hr"],
      effective_date: "2026-01-01",
      active_version_id: "v1",
      can_manage: true,
      acl: { departments: ["ops"], members: [] },
    };

    renderWithProviders(
      <DocumentSheets
        sheetDoc={{ doc: mockDoc, mode: "meta" }}
        onClose={vi.fn()}
        onTabChange={vi.fn()}
        directory={{ departments: ["ops", "finance"], members: [] }}
        busy={false}
        onRunAction={vi.fn()}
        onOpenVersionUrl={vi.fn()}
        onSaved={vi.fn()}
        bulkMetaOpen={false}
        selectedCount={0}
        onCloseBulkMeta={vi.fn()}
        onApplyBulkMetadata={vi.fn()}
      />,
    );

    expect(screen.getByRole("tab", { name: /Thông tin/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Phân quyền/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Phiên bản/i })).toBeInTheDocument();
    expect(screen.getByText("#hr")).toBeInTheDocument();

    const tagInput = screen.getByPlaceholderText("Thêm thẻ…");
    fireEvent.change(tagInput, { target: { value: "2026" } });
    fireEvent.keyDown(tagInput, { key: "Enter" });
    expect(screen.getByText("#2026")).toBeInTheDocument();
  });
});

describe("MembersPage", () => {
  it("renders members table, KPI counts, and opens create member dialog", async () => {
    const mockMembers: ManagedMember[] = [
      {
        id: "m-admin",
        subject: "sub-admin",
        display_name: "Quản trị viên",
        department: "ops",
        role: "admin",
        active: true,
        username: "admin",
        email: "admin@company.vn",
      },
      {
        id: "m-emp",
        subject: "sub-emp",
        display_name: "Nguyễn Minh",
        department: "finance",
        role: "employee",
        active: false,
        username: "minh",
        email: "minh@company.vn",
      },
    ];

    vi.mocked(apiWithHeaders).mockResolvedValue({
      data: mockMembers,
      headers: new Headers({ "X-Idp-Managed": "true" }),
    });

    renderWithProviders(<MembersPage currentMemberId="m-admin" />);

    await waitFor(() => {
      expect(screen.getAllByText("Nguyễn Minh").length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText("Đã khóa").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: /Thêm thành viên/i }));
    expect(screen.getByText("Thêm thành viên mới")).toBeInTheDocument();
    expect(screen.getByLabelText(/Tên đăng nhập/i)).toBeInTheDocument();
  });
});

describe("ProfileDialog", () => {
  it("submits updated display_name and job_title to PATCH /v1/me", async () => {
    const onProfileChange = vi.fn();
    const updatedProfile = {
      id: "m-alice",
      tenant_id: "t-alpha",
      role: "employee",
      department: "ops",
      display_name: "Nguyễn Thảo My",
      job_title: "Chuyên viên vận hành",
      has_avatar: false,
      avatar_version: null,
      model: "fake",
      features: { rag: true, agent: true },
    };
    vi.mocked(api).mockResolvedValue(updatedProfile);

    renderWithProviders(
      <ProfileDialog
        open
        onClose={vi.fn()}
        profile={{ ...updatedProfile, display_name: "alice", job_title: null }}
        username="alice"
        email="alice@ragent.test"
        themeMode="system"
        onSelectTheme={vi.fn()}
        onProfileChange={onProfileChange}
      />,
    );

    fireEvent.change(screen.getByLabelText("Tên hiển thị"), {
      target: { value: "Nguyễn Thảo My" },
    });
    fireEvent.change(screen.getByLabelText(/Chức danh/i), {
      target: { value: "Chuyên viên vận hành" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Lưu thay đổi/i }));

    await waitFor(() => {
      expect(vi.mocked(api)).toHaveBeenCalledWith(
        "/v1/me",
        expect.objectContaining({
          method: "PATCH",
          body: expect.stringContaining("Nguyễn Thảo My"),
        }),
      );
      expect(onProfileChange).toHaveBeenCalledWith(updatedProfile);
    });
  });
});

describe("NotificationCenter, BackgroundJobsTray & HomePage", () => {
  it("renders unread count badge and marks all notifications read", async () => {
    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path.startsWith("/v1/notifications/read-all")) return { marked: 1 };
      return {
        unread_count: 1,
        items: [
          {
            id: "n-1",
            kind: "approval_pending",
            title: "Cần phê duyệt: Đề xuất mua hàng",
            body: "Mua 2 màn hình 27 inch cho nhóm kỹ thuật",
            link_path: "/approvals",
            entity_type: "agent_run",
            entity_id: "run-1",
            read: false,
            read_at: null,
            created_at: new Date().toISOString(),
          },
        ],
      };
    });

    renderWithProviders(<NotificationCenter open onOpenChange={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText("Cần phê duyệt: Đề xuất mua hàng")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Đọc tất cả/i }));
    await waitFor(() => {
      expect(vi.mocked(api)).toHaveBeenCalledWith("/v1/notifications/read-all", { method: "POST" });
    });
  });

  it("renders failed background job with retry action", async () => {
    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path === "/v1/jobs/job-1/retry") return { id: "job-1", status: "queued" };
      return {
        active_count: 0,
        items: [
          {
            id: "job-1",
            kind: "ingest",
            target_id: "ver-1",
            status: "failed",
            stage: "Thất bại",
            title: "Chính sách bảo mật 2026.pdf",
            subtitle: "Lập chỉ mục · policy.pdf",
            error: "OCR timeout",
            attempts: 4,
            can_retry: true,
            link_path: "/docs",
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
          },
        ],
      };
    });

    renderWithProviders(<BackgroundJobsTray />);

    await waitFor(() => {
      expect(screen.getByText("Chính sách bảo mật 2026.pdf")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Thử lại/i }));
    await waitFor(() => {
      expect(vi.mocked(api)).toHaveBeenCalledWith("/v1/jobs/job-1/retry", { method: "POST" });
    });
  });

  it("renders HomePage summary KPIs and recent items", async () => {
    const mockProfile: Profile = {
      id: "m-linh",
      tenant_id: "t-alpha",
      role: "manager",
      department: "ops",
      display_name: "Linh Quản Lý",
      can_approve: true,
      model: "fake",
      features: { rag: true, agent: true },
    };
    const mockSummary: HomeSummary = {
      counts: {
        pending_approvals: 2,
        my_active_runs: 1,
        total_documents: 14,
        active_jobs: 0,
        unread_notifications: 3,
        active_delegations_out: 0,
        active_delegations_in: 0,
      },
      pending_approvals: [
        {
          approval_id: "ap-1",
          run_id: "r-1",
          workflow_id: "leave-request",
          request: "Xin nghỉ phép năm 2 ngày",
          requester_name: "Alice",
          department: "ops",
          expires_at: new Date(Date.now() + 5 * 3600_000).toISOString(),
          created_at: new Date().toISOString(),
        },
      ],
      my_recent_runs: [],
      recent_documents: [
        {
          id: "d-1",
          title: "Quy định làm việc từ xa",
          category: "policy",
          status: "ready",
          owner_name: "Admin",
          updated_at: new Date().toISOString(),
        },
      ],
      recent_conversations: [],
      active_delegations: [],
    };
    vi.mocked(api).mockResolvedValue(mockSummary);

    renderWithProviders(<HomePage profile={mockProfile} onOpenNotifications={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText("Xin nghỉ phép năm 2 ngày")).toBeInTheDocument();
    });
    expect(screen.getByText("Quy định làm việc từ xa")).toBeInTheDocument();
    expect(screen.getByText("14")).toBeInTheDocument();
  });
});

describe("Group 2 Productivity UX (Pin/Rename, Shortcuts, Onboarding, Support)", () => {
  it("groups pinned conversations first and supports inline rename & pin toggle", async () => {
    const onTogglePin = vi.fn();
    const onRename = vi.fn();
    const items: ConversationSummary[] = [
      {
        id: "c-1",
        title: "Chính sách WFH",
        pinned: true,
        message_count: 4,
        updated_at: new Date().toISOString(),
      },
      {
        id: "c-2",
        title: "Hỏi quy trình hoàn ứng",
        pinned: false,
        message_count: 2,
        updated_at: new Date().toISOString(),
      },
    ];

    renderWithProviders(
      <HistoryPanel
        conversations={items}
        activeConversationId="c-1"
        search=""
        onSearchChange={vi.fn()}
        loading={false}
        onNew={vi.fn()}
        onSelect={vi.fn()}
        onTogglePin={onTogglePin}
        onRename={onRename}
        onRequestDelete={vi.fn()}
      />,
    );

    expect(screen.getByText("Đã ghim")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Bỏ ghim hội thoại Chính sách WFH/i }));
    expect(onTogglePin).toHaveBeenCalledWith(items[0]);

    fireEvent.click(screen.getByRole("button", { name: /Đổi tên hội thoại Chính sách WFH/i }));
    const input = screen.getByLabelText("Đổi tên hội thoại");
    fireEvent.change(input, { target: { value: "Quy định WFH 2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu tên hội thoại" }));
    await waitFor(() => {
      expect(onRename).toHaveBeenCalledWith(items[0], "Quy định WFH 2026");
    });
  });

  it("renders ShortcutsDialog and OnboardingDialog cleanly", () => {
    const profile: Profile = {
      id: "m-alice",
      tenant_id: "t-alpha",
      role: "employee",
      department: "ops",
      display_name: "Alice",
      model: "fake",
      features: { rag: true, agent: true },
    };

    renderWithProviders(
      <>
        <ShortcutsDialog open onClose={vi.fn()} />
        <OnboardingDialog
          open
          profile={profile}
          onClose={vi.fn()}
          onNavigate={vi.fn()}
          onOpenProfile={vi.fn()}
        />
      </>,
    );

    expect(screen.getByText("Bảng phím tắt")).toBeInTheDocument();
    expect(screen.getByText(/Chào mừng Alice đến với Ragent!/i)).toBeInTheDocument();
  });

  it("submits SupportFeedbackDialog to POST /v1/support/feedback", async () => {
    vi.mocked(api).mockResolvedValue({ id: "fb-12345678", kind: "bug", status: "open" });
    const onClose = vi.fn();

    renderWithProviders(<SupportFeedbackDialog open pagePath="/docs" onClose={onClose} />);

    fireEvent.click(screen.getByRole("button", { name: /Báo lỗi/i }));
    fireEvent.change(screen.getByLabelText(/Tiêu đề ngắn gọn/i), {
      target: { value: "Lỗi tải trước PDF" },
    });
    fireEvent.change(screen.getByLabelText(/Mô tả chi tiết/i), {
      target: { value: "File PDF scan trên 10MB tải hơi chậm." },
    });
    fireEvent.click(screen.getByRole("button", { name: /Gửi phản hồi/i }));

    await waitFor(() => {
      expect(vi.mocked(api)).toHaveBeenCalledWith(
        "/v1/support/feedback",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining("Lỗi tải trước PDF"),
        }),
      );
      expect(onClose).toHaveBeenCalled();
    });
  });
});

describe("Group 3 Enterprise Security & Admin (Sessions, Audit, AdminConsole)", () => {
  it("lists active sessions in ProfileDialog and logs out other devices", async () => {
    const mockProfile: Profile = {
      id: "m-alice",
      tenant_id: "t-alpha",
      role: "employee",
      department: "ops",
      display_name: "Alice",
      model: "fake",
      features: { rag: true, agent: true },
    };

    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path === "/v1/me/sessions/logout-others") return { revoked: 1 };
      return {
        enabled: true,
        current_session_id: "sid-1",
        items: [
          {
            id: "sid-1",
            ip_address: "10.0.0.1",
            started_at: new Date().toISOString(),
            last_access_at: new Date().toISOString(),
            clients: ["ragent-web"],
            is_current: true,
          },
          {
            id: "sid-2",
            ip_address: "10.0.0.2",
            started_at: new Date().toISOString(),
            last_access_at: new Date().toISOString(),
            clients: ["ragent-web"],
            is_current: false,
          },
        ],
      };
    });

    renderWithProviders(
      <ProfileDialog
        open
        initialTab="sessions"
        onClose={vi.fn()}
        profile={mockProfile}
        username="alice"
        themeMode="system"
        onSelectTheme={vi.fn()}
        onProfileChange={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Thiết bị hiện tại")).toBeInTheDocument();
    });
    expect(screen.getByText("10.0.0.2")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Đăng xuất tất cả thiết bị khác/i }));
    await waitFor(() => {
      expect(vi.mocked(api)).toHaveBeenCalledWith("/v1/me/sessions/logout-others", {
        method: "POST",
      });
    });
  });

  it("renders AuditPage rows and AdminConsolePage analytics & service health", async () => {
    vi.mocked(api).mockImplementation(async (path: string) => {
      if (path === "/v1/agent/workflows") return [{ id: "purchase", label: "Mua hàng" }];
      if (path.startsWith("/v1/admin/audit")) {
        return {
          total: 1,
          actions: ["decision_approve"],
          items: [
            {
              id: "ev-1",
              run_id: "run-99",
              workflow_id: "purchase",
              request_snippet: "Mua 2 màn hình 27 inch",
              department: "ops",
              action: "decision_approve",
              actor_id: "m-linh",
              actor_name: "Linh Manager",
              details: { comment: "OK" },
              created_at: new Date().toISOString(),
            },
          ],
        };
      }
      if (path === "/v1/admin/analytics") {
        return {
          kpis: {
            total_members: 12,
            active_members: 10,
            total_conversations: 45,
            messages_7d: 88,
            messages_30d: 310,
            feedback_up: 18,
            feedback_down: 2,
            satisfaction_pct: 90.0,
            total_documents: 30,
            ready_documents: 29,
            failed_documents: 1,
            total_runs: 15,
            succeeded_runs: 12,
            pending_runs: 2,
            open_support_feedback: 1,
          },
          by_department: [{ department: "ops", members: 5, documents: 12, runs: 8 }],
          by_workflow: [{ workflow_id: "purchase", total: 8, succeeded: 7, pending: 1, failed: 0 }],
          support_feedback: [
            {
              id: "fb-1",
              kind: "bug",
              subject: "Lỗi hiển thị bảng",
              description: "Cột ngày bị xuống dòng.",
              page_path: "/docs",
              status: "open",
              member_name: "Alice",
              created_at: new Date().toISOString(),
            },
          ],
          services_health: [
            { name: "PostgreSQL", status: "ok", detail: "Cơ sở dữ liệu chính" },
            { name: "Keycloak SSO Admin", status: "ok", detail: "Đã kết nối" },
          ],
        };
      }
      return {};
    });

    const adminProfile: Profile = {
      id: "m-admin",
      tenant_id: "t-alpha",
      role: "admin",
      department: "ops",
      display_name: "Admin",
      model: "fake",
      features: { rag: true, agent: true },
    };

    renderWithProviders(
      <>
        <AuditPage />
        <AdminConsolePage profile={adminProfile} onProfileChange={vi.fn()} />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByText("Mua 2 màn hình 27 inch")).toBeInTheDocument();
      expect(screen.getByText("PostgreSQL")).toBeInTheDocument();
      expect(screen.getByText("Lỗi hiển thị bảng")).toBeInTheDocument();
    });
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { CommandMenu } from "@/components/command-menu";
import { ErrorBoundary } from "@/components/error-boundary";
import { MarkdownContent } from "@/components/markdown";
import { ProfileDialog } from "@/components/profile-dialog";
import { ToastProvider } from "@/components/ui/toast";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApprovalsPage } from "@/features/approvals/ApprovalsPage";
import { HistoryPanel } from "@/features/ask/HistoryPanel";
import { DocumentSheets } from "@/features/documents/DocumentSheets";
import { MembersPage } from "@/features/members/MembersPage";
import type { Citation, ConversationSummary, DocumentRow, ManagedMember, Run } from "@/lib/types";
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
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ToastProvider>{ui}</ToastProvider>
      </TooltipProvider>
    </QueryClientProvider>,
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

    vi.mocked(api).mockResolvedValue(mockRuns);

    renderWithProviders(<ApprovalsPage />);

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

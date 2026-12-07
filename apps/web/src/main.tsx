import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowRight, ArrowUpRight, BookOpen, Boxes, Check, ChevronRight, CircleUserRound, FileText,
  FlaskConical, LogOut, MessageSquare, Search, ShieldCheck, Upload, Workflow,
} from "lucide-react";
import { api, auth, initializeAuth, json, source } from "./api";
import "./style.css";

type Profile = { id: string; tenant_id: string; role: string; department: string; model: string; features: { rag: boolean; agent: boolean } };
type Citation = {
  title: string; page: number | null; page_end?: number | null; headings?: string[];
  quote: string; url: string; chunk_id: string;
};
type Answer = { status: string; answer: string; citations: Citation[]; conversation_id: string };
type Hit = {
  document_id: string; version_id: string; chunk_id: string; title: string;
  page: number | null; page_end?: number | null; headings?: string[]; score?: number | null; text: string;
};
type ACL = { members: string[]; departments: string[] };
type DocumentRow = {
  id: string; title: string; status: string; active_version_id: string | null; can_manage: boolean; acl?: ACL; error?: string;
};
type Proposal = { sku: string; quantity: number; inventory: { unit_price_cents: number; currency: string } };
type WorkflowOption = { id: string; title: string };
type Run = {
  id: string; status: string; request: string; proposal: Proposal | { summary: string } | null;
  approval: { id: string; proposal_hash: string; decision: string | null } | null;
  result: { order_id?: string; ticket_id?: string; code?: string } | null;
  knowledge?: { title: string; url: string }[];
};
type Evaluation = { id: string; status: string; result?: object };
type Tab = "ask" | "docs" | "agent" | "approval" | "eval";
const documentExtensions = ".pdf,.docx,.txt,.md,.html";
const nav: { id: Tab; label: string; icon: typeof Search }[] = [
  { id: "ask", label: "Hỏi đáp & tìm kiếm", icon: MessageSquare },
  { id: "docs", label: "Tài liệu", icon: BookOpen },
  { id: "agent", label: "Yêu cầu nghiệp vụ", icon: Workflow },
  { id: "approval", label: "Phê duyệt", icon: ShieldCheck },
  { id: "eval", label: "Đánh giá", icon: FlaskConical },
];

const statusLabels: Record<string, string> = {
  queued: "Đang chờ", processing: "Đang xử lý", ready: "Sẵn sàng", failed: "Lỗi",
  superseded: "Đã thay thế", archived: "Đã lưu trữ",
  pending_approval: "Chờ phê duyệt", approved: "Đã duyệt", succeeded: "Hoàn tất",
  rejected: "Đã từ chối", rejected_pending: "Đang ghi nhận từ chối", denied: "Bị chặn",
  needs_reconciliation: "Cần đối soát",
};
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const sourceMeta = (page: number | null, pageEnd?: number | null, headings?: string[]) => {
  const parts: string[] = [];
  if (page) parts.push(pageEnd && pageEnd !== page ? `Trang ${page}–${pageEnd}` : `Trang ${page}`);
  const section = headings?.at(-1);
  if (section) parts.push(section);
  return parts.length ? ` · ${parts.join(" · ")}` : "";
};

function Mark() {
  return <span className="mark"><Boxes size={22} strokeWidth={1.8} /></span>;
}

function State({ value }: { value: string }) {
  return <span className={`state ${value}`}>{statusLabels[value] || value}</span>;
}

function Empty({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return <div className="empty"><span className="empty-icon">{icon}</span>{children}</div>;
}

function ErrorText({ error }: { error: string }) {
  return error ? <p className="error" role="alert">{error}</p> : null;
}

function useWork() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function work(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await task(); } catch (caught) { setError(message(caught)); } finally { setBusy(false); }
  }
  return { busy, error, work, setError };
}

async function openSource(path: string, title: string, page: number | null) {
  const content = await source(path);
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  if (content.type === "application/pdf") {
    link.href = page ? `${url}#page=${page}` : url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  } else {
    link.href = url;
    link.download = title;
  }
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function Ask() {
  const [mode, setMode] = useState<"chat" | "search">("chat");
  const [query, setQuery] = useState("");
  const [turns, setTurns] = useState<{ question: string; response: Answer }[]>([]);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const { busy, error, work } = useWork();

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    void work(async () => {
      if (mode === "chat") {
        const conversation_id = turns.at(-1)?.response.conversation_id;
        const result = await api<Answer>("/v1/chat", json("POST", { question: query, conversation_id }));
        const current = await api<typeof turns>(`/v1/conversations/${result.conversation_id}`);
        setTurns(current);
        setQuery("");
      } else {
        setHits(await api<Hit[]>("/v1/search", json("POST", { query })));
      }
    });
  }

  return <div className="stack">
    <div className="card ask-card">
      <div className="segmented" aria-label="Chế độ tìm kiếm">
        <button aria-pressed={mode === "chat"} onClick={() => setMode("chat")}><MessageSquare size={15} /> Hỏi đáp</button>
        <button aria-pressed={mode === "search"} onClick={() => setMode("search")}><Search size={15} /> Tìm kiếm</button>
      </div>
      <form onSubmit={submit} className="query">
        <label className="sr-only" htmlFor="query">Câu hỏi hoặc từ khóa</label>
        <input id="query" value={query} maxLength={2000} onChange={e => setQuery(e.target.value)}
          placeholder={mode === "chat" ? "Ví dụ: Thời hạn duyệt yêu cầu mua hàng là bao lâu?" : "Nhập từ khóa hoặc chủ đề"} />
        <button className="primary" disabled={busy || !query.trim()}>{busy ? "Đang xử lý…" : "Gửi"} <ArrowRight size={16} /></button>
      </form>
      <ErrorText error={error} />
    </div>
    {mode === "chat" && (turns.length ? turns.map(({ question, response }, index) =>
      <article className="card answer" key={index}>
        <h2>{question}</h2><p>{response.answer}</p>
        {response.citations.map((citation, i) =>
          <button className="citation" key={`${citation.chunk_id}-${i}`}
            onClick={() => void work(() => openSource(citation.url, citation.title, citation.page))}>
            <FileText size={18} /><span><strong>{citation.title}{sourceMeta(citation.page, citation.page_end, citation.headings)}</strong>
              <small>{citation.quote}</small></span><ArrowUpRight size={16} />
          </button>)}
      </article>
    ) : <Empty icon={<BookOpen size={25} />}>Đặt câu hỏi để xem câu trả lời và tài liệu trích dẫn.</Empty>)}
    {mode === "search" && (hits?.length ? hits.map(hit =>
      <article className="card answer" key={hit.chunk_id}>
        <button className="text-button" onClick={() => void work(() => openSource(
          `/v1/documents/${hit.document_id}/versions/${hit.version_id}/content`, hit.title, hit.page))}>
          {hit.title}{sourceMeta(hit.page, hit.page_end, hit.headings)}<ArrowUpRight size={15} />
        </button>
        <p>{hit.text}</p>
      </article>
    ) : <Empty icon={<Search size={24} />}>{hits ? "Không tìm thấy kết quả bạn được phép đọc." : "Nhập truy vấn để tìm trong tài liệu."}</Empty>)}
  </div>;
}

function Documents() {
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [editing, setEditing] = useState("");
  const [shared, setShared] = useState({ departments: "", members: "" });
  const { busy, error, work, setError } = useWork();
  const load = async () => setDocuments(await api<DocumentRow[]>("/v1/documents"));
  useEffect(() => {
    void load().catch(e => setError(message(e)));
    const timer = setInterval(() => void load().catch(e => setError(message(e))), 2500);
    return () => clearInterval(timer);
  }, []);
  async function upload(file: File, path: string) {
    const body = new FormData();
    body.set("file", file);
    await api(path, { method: "POST", body });
    await load();
  }
  return <div className="stack">
    <div className="card upload-bar">
      <div><h2>Thư viện tài liệu</h2><p>PDF, DOCX, TXT, MD, HTML · tối đa 20 MB</p></div>
      <label className="primary file-button"><Upload size={17} /> Tải tài liệu
        <input type="file" accept={documentExtensions} disabled={busy} onChange={e => {
          const file = e.target.files?.[0];
          if (file) void work(() => upload(file, "/v1/documents"));
          e.target.value = "";
        }} />
      </label>
    </div>
    <ErrorText error={error} />
    <div className="card records">
      {documents.length === 0 ? <Empty icon={<FileText size={24} />}>Tải tài liệu đầu tiên để bắt đầu.</Empty> :
        documents.map(doc => <div className="record" key={doc.id}>
          <div className="record-main">
            <FileText size={20} className="record-icon" />
            <div className="record-title"><strong>{doc.title}</strong><State value={doc.status} />
              {doc.error && <small className="record-error">{doc.error}</small>}</div>
            <div className="record-actions">
              {doc.active_version_id && <button className="text-button" onClick={() => void work(() => openSource(
                `/v1/documents/${doc.id}/versions/${doc.active_version_id}/content`, doc.title, null))}>Mở <ArrowUpRight size={15} /></button>}
              {doc.can_manage && <>
                <label className="secondary file-button">Phiên bản mới
                  <input type="file" accept={documentExtensions} disabled={busy} onChange={e => {
                    const file = e.target.files?.[0];
                    if (file) void work(() => upload(file, `/v1/documents/${doc.id}/versions`));
                    e.target.value = "";
                  }} />
                </label>
                {doc.status === "failed" && <button className="secondary" disabled={busy} onClick={() => void work(async () => {
                  await api(`/v1/documents/${doc.id}/retry`, { method: "POST" }); await load();
                })}>Thử lại</button>}
                <button className="secondary" onClick={() => {
                  setEditing(editing === doc.id ? "" : doc.id);
                  setShared({ departments: doc.acl?.departments.join(", ") || "", members: doc.acl?.members.join(", ") || "" });
                }}>Chia sẻ</button>
                <button className="text-button danger" disabled={busy} onClick={() => {
                  if (window.confirm(`Xóa ${doc.title} và các phiên bản của tài liệu?`)) void work(async () => {
                    await api(`/v1/documents/${doc.id}`, { method: "DELETE" }); await load();
                  });
                }}>Xóa</button>
              </>}
            </div>
          </div>
          {editing === doc.id && <form className="acl-form" onSubmit={e => {
            e.preventDefault();
            void work(async () => {
              const values = (text: string) => text.split(",").map(value => value.trim()).filter(Boolean);
              await api(`/v1/documents/${doc.id}/acl`, json("PATCH", {
                departments: values(shared.departments), members: values(shared.members),
              }));
              setEditing(""); await load();
            });
          }}>
            <label>Phòng ban <input placeholder="ops, finance" value={shared.departments}
              onChange={e => setShared({ ...shared, departments: e.target.value })} /></label>
            <label>ID người dùng <input placeholder="Phân cách bằng dấu phẩy" value={shared.members}
              onChange={e => setShared({ ...shared, members: e.target.value })} /></label>
            <button className="primary" disabled={busy}>Lưu quyền</button>
          </form>}
        </div>)}
    </div>
  </div>;
}

function RunDetails({ run, children }: { run: Run; children?: ReactNode }) {
  const proposal = run.proposal;
  return <article className="card answer">
    <div className="run-heading"><h2>{run.request}</h2><State value={run.status} /></div>
    {proposal && "sku" in proposal && <dl className="details">
      <div><dt>Mã hàng</dt><dd>{proposal.sku}</dd></div>
      <div><dt>Số lượng</dt><dd>{proposal.quantity}</dd></div>
      <div><dt>Tổng dự kiến</dt><dd>{new Intl.NumberFormat("vi-VN", { style: "currency", currency: proposal.inventory.currency })
        .format(proposal.inventory.unit_price_cents * proposal.quantity / 100)}</dd></div>
    </dl>}
    {run.knowledge?.map(item => <button className="citation" key={item.url}
      onClick={() => void openSource(item.url, item.title, null).catch(error => window.alert(message(error)))}>
      <FileText size={18} /><span>{item.title}</span><ArrowUpRight size={16} />
    </button>)}
    {run.result?.ticket_id && <p>Mã ticket sandbox <code>{run.result.ticket_id}</code></p>}
    {run.result?.order_id && <p>Mã đơn sandbox <code>{run.result.order_id}</code></p>}
    {run.result?.code && <p>Mã kết quả <code>{run.result.code}</code></p>}
    {children}
  </article>;
}

function Agent() {
  const [workflows, setWorkflows] = useState<WorkflowOption[]>([]);
  const [selected, setSelected] = useState("");
  const [request, setRequest] = useState("");
  const [run, setRun] = useState<Run | null>(null);
  const [runId, setRunId] = useState("");
  const { busy, error, work, setError } = useWork();
  useEffect(() => {
    void api<WorkflowOption[]>("/v1/agent/workflows").then(items => {
      setWorkflows(items);
      setSelected(items[0]?.id || "");
    }).catch(e => setError(message(e)));
  }, []);
  useEffect(() => {
    if (!runId) return;
    const load = () => api<Run>(`/v1/agent/runs/${runId}`).then(setRun).catch(e => setError(message(e)));
    void load();
    const timer = setInterval(load, 1800);
    return () => clearInterval(timer);
  }, [runId]);
  return <div className="stack">
    <form className="card ask-card" onSubmit={e => {
      e.preventDefault();
      void work(async () => {
        const result = await api<{ id: string }>("/v1/agent/runs", json("POST", { workflow_id: selected, input: { request } }));
        setRun(null); setRunId(result.id); setRequest("");
      });
    }}>
      <label htmlFor="workflow-choice">Quy trình</label>
      <select id="workflow-choice" value={selected} onChange={e => setSelected(e.target.value)}>
        {workflows.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}
      </select>
      <label htmlFor="purchase">Mô tả yêu cầu</label>
      <div className="query">
        <input id="purchase" value={request} maxLength={2000} placeholder={selected === "purchase" ? "Ví dụ: Mua 2 máy LAP-100" : "Ví dụ: Máy tính không kết nối được VPN"}
          onChange={e => setRequest(e.target.value)} />
        <button className="primary" disabled={busy || !selected || !request.trim()}>Gửi yêu cầu <ArrowRight size={16} /></button>
      </div>
      <ErrorText error={error} />
    </form>
    {run ? <RunDetails run={run} /> : <Empty icon={<Workflow size={24} />}>
      {runId ? "Đang xử lý yêu cầu…" : "Chọn quy trình và gửi yêu cầu để theo dõi kết quả."}
    </Empty>}
  </div>;
}

function Approvals() {
  const [runs, setRuns] = useState<Run[]>([]);
  const { busy, error, work, setError } = useWork();
  const load = async () => setRuns(await api<Run[]>("/v1/approvals"));
  useEffect(() => {
    const update = () => void load().catch(e => setError(message(e)));
    update();
    const timer = setInterval(update, 2200);
    return () => clearInterval(timer);
  }, []);
  return <div className="stack">
    <ErrorText error={error} />
    {runs.length ? runs.map(run => <RunDetails key={run.id} run={run}>
      <div className="decision">
        {(["reject", "approve"] as const).map(decision => <button
          className={decision === "approve" ? "primary" : "secondary"} key={decision}
          disabled={busy} onClick={() => void work(async () => {
            if (!run.approval) return;
            await api(`/v1/approvals/${run.approval.id}/decision`,
              json("POST", { decision, proposal_hash: run.approval.proposal_hash }));
            await load();
          })}>{decision === "approve" ? <><Check size={17} /> Duyệt yêu cầu</> : "Từ chối"}</button>)}
      </div>
    </RunDetails>) : <Empty icon={<ShieldCheck size={26} />}>Hiện không có yêu cầu chờ phê duyệt.</Empty>}
  </div>;
}

function Evaluate() {
  const [evaluation, setEvaluation] = useState<Evaluation | null>(null);
  const { busy, error, work, setError } = useWork();
  useEffect(() => {
    if (!evaluation || evaluation.status !== "queued") return;
    const timer = setInterval(() => void api<Evaluation>(`/v1/evaluations/${evaluation.id}`)
      .then(setEvaluation).catch(e => setError(message(e))), 2400);
    return () => clearInterval(timer);
  }, [evaluation?.id, evaluation?.status]);
  return <div className="stack">
    <div className="card upload-bar">
      <div><h2>Golden dataset v1</h2><p>Câu hỏi Việt–Anh và các trường hợp thiếu bằng chứng.</p></div>
      <button className="primary" disabled={busy || evaluation?.status === "queued"} onClick={() => void work(async () =>
        setEvaluation(await api<Evaluation>("/v1/evaluations", json("POST", { dataset: "golden-v1" })))
      )}><FlaskConical size={16} /> Chạy đánh giá</button>
    </div>
    <ErrorText error={error} />
    {evaluation && <article className="card answer"><State value={evaluation.status} />
      {evaluation.result && <pre>{JSON.stringify(evaluation.result, null, 2)}</pre>}
    </article>}
  </div>;
}

const descriptions: Record<Tab, string> = {
  ask: "Tra cứu tài liệu trong phạm vi quyền truy cập của bạn.",
  docs: "Tải lên, thay thế và chia sẻ tài liệu trong tổ chức.",
  agent: "Gửi yêu cầu theo quy trình đã được bật và theo dõi phê duyệt.",
  approval: "Xem xét đề xuất từ phòng ban của bạn.",
  eval: "Đo chất lượng truy xuất và trích dẫn trên bộ câu hỏi có nhãn.",
};

function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("ask");
  useEffect(() => {
    void initializeAuth()
      .then(async authenticated => {
        if (authenticated) {
          const account = await api<Profile>("/v1/me");
          if (!account.features.rag) setTab("agent");
          setProfile(account);
        }
      }).catch(e => setError(message(e))).finally(() => setReady(true));
  }, []);

  if (!profile) return <main className="login">
    <div className="login-card">
      <Mark /><h1>Ragent</h1><p>Không gian tra cứu tài liệu và xử lý yêu cầu nội bộ.</p>
      <ErrorText error={error} />
      {ready && auth ? <button className="primary" onClick={() => void auth.login()}>Đăng nhập <ArrowRight size={18} /></button>
        : !ready && <p role="status">Đang kết nối đăng nhập…</p>}
    </div>
  </main>;

  const menu = nav.filter(item => (item.id === "agent" || item.id === "approval" ? profile.features.agent : profile.features.rag)
    && (item.id !== "approval" || profile.role === "manager")
    && (item.id !== "eval" || profile.role === "operator"));
  return <div className="layout">
    <aside className="sidebar">
      <div className="brand"><Mark /><div><strong>Ragent</strong><small>Tri thức nội bộ</small></div></div>
      <nav aria-label="Điều hướng chính">
        {menu.map(({ id, label, icon: Icon }) => <button
          key={id} aria-current={id === tab ? "page" : undefined}
          onClick={() => setTab(id)}><Icon size={19} /><span>{label}</span>{id === tab && <ChevronRight size={15} />}</button>)}
      </nav>
      <div className="account"><CircleUserRound size={25} /><div><strong>{auth.tokenParsed?.preferred_username}</strong>
        <small>{profile.department} · {profile.role}</small></div>
        <button className="icon-button" title="Đăng xuất" aria-label="Đăng xuất" onClick={() => void auth.logout()}><LogOut size={18} /></button>
      </div>
    </aside>
    <main className="main">
      <header className="page-heading"><div><h1>{nav.find(item => item.id === tab)?.label}</h1>
        <p>{descriptions[tab]}</p></div>{profile.model === "fake" && <span className="mode"><FlaskConical size={15} /> Chế độ mô phỏng</span>}</header>
      {profile.features.rag && <div hidden={tab !== "ask"}><Ask /></div>}
      {tab === "docs" && <Documents />}
      {profile.features.agent && <div hidden={tab !== "agent"}><Agent /></div>}
      {tab === "approval" && <Approvals />}
      {tab === "eval" && <Evaluate />}
    </main>
  </div>;
}

createRoot(document.getElementById("root")!).render(<App />);

export type Tab = "home" | "ask" | "docs" | "agent" | "approval" | "members" | "audit" | "admin" | "eval";

export type WorkspaceBranding = {
  name: string;
  brand_name?: string | null;
  brand_tagline?: string | null;
  maintenance_notice?: string | null;
};

export type Profile = {
  id: string;
  tenant_id: string;
  role: string;
  department: string;
  display_name?: string | null;
  job_title?: string | null;
  has_avatar?: boolean;
  avatar_version?: string | null;
  model: string;
  can_approve?: boolean;
  can_manage_members?: boolean;
  can_view_audit?: boolean;
  can_manage_workspace?: boolean;
  workspace?: WorkspaceBranding;
  features: { rag: boolean; agent: boolean };
};

export type ManagedMember = {
  id: string;
  subject: string;
  display_name: string | null;
  job_title?: string | null;
  department: string;
  role: "employee" | "manager" | "admin" | "operator" | string;
  active: boolean;
  has_avatar?: boolean;
  avatar_version?: string | null;
  username?: string | null;
  email?: string | null;
};

export type Citation = {
  document_id?: string;
  version_id?: string;
  title: string;
  page: number | null;
  page_end?: number | null;
  headings?: string[];
  quote: string;
  url: string;
  chunk_id: string;
};

export type FeedbackRating = "up" | "down";
export type FeedbackReason = "wrong_answer" | "missing_info" | "bad_citation" | "incomplete" | "other";

export type MessageFeedback = {
  message_id: string;
  rating: FeedbackRating;
  reason?: FeedbackReason | null;
  comment?: string | null;
  updated_at: string;
};

export type Answer = {
  status: string;
  answer: string;
  citations: Citation[];
  conversation_id: string;
  message_id?: string | null;
  model?: string;
};

export type ChatTurn = {
  message_id?: string;
  question: string;
  response: Answer;
  feedback?: MessageFeedback | null;
};

export type FeedbackLogItem = {
  message_id: string;
  rating: FeedbackRating;
  reason?: FeedbackReason | null;
  comment?: string | null;
  status: string;
  question: string;
  answer: string;
  citations_count: number;
  cited_titles: string[];
  member_name: string;
  readable: boolean;
  created_at: string;
  updated_at: string;
};

export type FeedbackReport = {
  summary: {
    total: number;
    up: number;
    down: number;
    satisfaction_rate: number | null;
    by_reason: Record<string, number>;
  };
  items: FeedbackLogItem[];
};

export type ConversationSummary = {
  id: string;
  title: string;
  pinned?: boolean;
  message_count: number;
  updated_at: string;
};

export type Hit = {
  document_id: string;
  version_id: string;
  chunk_id: string;
  title: string;
  page: number | null;
  page_end?: number | null;
  headings?: string[];
  score?: number | null;
  text: string;
};

export type SourceSelection = {
  title: string;
  url: string;
  page: number | null;
  page_end?: number | null;
  headings?: string[];
  quote: string;
  score?: number | null;
};

export type ACL = {
  members: string[];
  departments: string[];
};

export type DirectoryMember = {
  id: string;
  subject: string;
  display_name?: string | null;
  department: string;
  role: string;
};

export type TenantDirectory = {
  departments: string[];
  members: DirectoryMember[];
};

export type DocumentRow = {
  id: string;
  owner_id?: string;
  title: string;
  status: string;
  active_version_id: string | null;
  latest_version_id?: string | null;
  can_manage: boolean;
  bookmarked?: boolean;
  media_type?: string | null;
  source_id?: string | null;
  category?: string | null;
  tags?: string[];
  effective_date?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  acl?: ACL;
  error?: string;
};

export type DocumentSummary = {
  total: number;
  ready: number;
  processing: number;
  queued: number;
  failed: number;
  bookmarked?: number;
};

export type DocumentVersionRow = {
  id: string;
  filename: string;
  media_type: string;
  status: string;
  is_active: boolean;
  is_latest: boolean;
  content_hash: string;
  url: string | null;
};

export type Facets = {
  categories: string[];
  tags: string[];
  departments: string[];
  source_ids: string[];
  media_types: string[];
};

export type QueryFilters = {
  document_ids?: string[];
  categories?: string[];
  tags?: string[];
  tags_match?: "any" | "all";
  departments?: string[];
  source_ids?: string[];
  media_types?: string[];
  effective_from?: string;
  effective_to?: string;
};

export type Proposal = {
  sku: string;
  quantity: number;
  inventory: { unit_price_cents: number; currency: string; on_hand?: number };
};

export type TicketProposal = {
  summary: string;
};

export type ExpenseProposal = {
  category: string;
  amount: number;
  currency: string;
  expense_date: string;
  merchant: string;
  description: string;
  has_receipt: boolean;
};

export type LeaveProposal = {
  leave_type: string;
  start_date: string;
  end_date: string;
  days: number;
  reason: string;
  remaining_balance_days: number;
};

export type AccessProposal = {
  resource: string;
  access_level: string;
  duration_days: number;
  justification: string;
  risk_level: string;
};

export type DocumentPublishProposal = {
  document_id: string;
  document_title: string;
  target_departments: string[];
  category?: string | null;
  summary: string;
};

export type OnboardingProposal = {
  employee_name: string;
  role_title: string;
  department: string;
  start_date: string;
  equipment_bundle: string[];
  systems: string[];
};

export type VendorContractProposal = {
  vendor_name: string;
  service_scope: string;
  contract_value: number;
  currency: string;
  duration_months: number;
  has_nda: boolean;
};

export type AnyProposal =
  | Proposal
  | TicketProposal
  | ExpenseProposal
  | LeaveProposal
  | AccessProposal
  | DocumentPublishProposal
  | OnboardingProposal
  | VendorContractProposal;

export type WorkflowOption = {
  id: string;
  version?: number;
  title: string;
  description?: string;
  approver_role?: string;
  placeholder?: string;
};

export type CatalogItem = {
  sku: string;
  name: string;
  on_hand: number;
  unit_price_cents: number;
  currency: string;
};

export type WorkflowRouteSuggestion = {
  workflow_id: string;
  confidence: number;
  reason: string;
};

export type AuditEventItem = {
  action: string;
  actor_id?: string | null;
  actor_name?: string | null;
  details?: Record<string, unknown> | null;
  created_at: string;
};

export type AttachmentItem = {
  id: string;
  kind: "receipt" | "nda" | "quote" | "medical_note" | "supporting" | string;
  filename: string;
  media_type: string;
  size_bytes: number;
  url: string;
  created_at: string;
};

export type ApprovalItem = {
  id: string;
  proposal_hash: string;
  action_key?: string;
  step_order?: number;
  required_role?: string;
  expires_at?: string;
  decision: string | null;
  decided_by?: string | null;
  decided_by_name?: string | null;
  decided_at?: string | null;
  comment?: string | null;
};

export type GroundedHint = {
  version_id: string;
  document_id: string;
  title: string;
  page: number | null;
  quote: string;
  url: string;
};

export type PolicyReference = {
  version_id: string;
  document_id: string;
  title: string;
  page: number | null;
  excerpt: string;
  url: string;
};

export type RunAnalysis = {
  kind?: string;
  category?: "network" | "hardware" | "software" | "access" | "other" | string;
  priority?: "low" | "medium" | "high" | "urgent" | string;
  risk_level?: "low" | "medium" | "high" | string;
  warnings?: string[];
  suggested_steps?: string[];
  grounded_hints?: GroundedHint[];
  policy_references?: PolicyReference[];
  total_cents?: number;
  currency?: string;
  policy?: {
    require_approval: boolean;
    approver_role: string;
    reason: string;
    approval_steps?: string[];
  };
};

export type Run = {
  id: string;
  status: string;
  request: string;
  workflow_id?: string;
  workflow_version?: number;
  created_at?: string;
  updated_at?: string;
  requester?: {
    id: string;
    display_name?: string | null;
    department: string;
  } | null;
  proposal: AnyProposal | null;
  analysis?: RunAnalysis | null;
  approval: ApprovalItem | null;
  approval_history?: ApprovalItem[];
  attachments?: AttachmentItem[];
  tool_execution?: {
    action_key: string;
    status: string;
    execution_key: string;
    created_at: string;
  } | null;
  result: {
    order_id?: string;
    ticket_id?: string;
    expense_id?: string;
    leave_id?: string;
    grant_id?: string;
    publish_id?: string;
    onboarding_id?: string;
    contract_id?: string;
    code?: string;
    detail?: string;
    error?: string;
    meta?: Record<string, unknown>;
  } | null;
  knowledge?: { title: string; url: string }[];
  audit_events?: AuditEventItem[];
};

export type EvaluationDatasetInfo = {
  id: string;
  version: string;
  description?: string;
  cases: number;
  test_cases: number;
  chitchat_cases: number;
};

export type EvaluationVariant = {
  metrics: Record<string, number>;
  denominators?: Record<string, number>;
  by_category?: Record<string, Record<string, number>>;
  failures?: { id: string; type: string; category?: string; language?: string }[];
};

export type EvaluationRouterResult = {
  enabled: boolean;
  cases: number;
  positives?: number;
  negatives?: number;
  threshold?: number | null;
  metrics: Record<string, number>;
  failures?: { id: string; type: string; text: string; expected?: string; got?: string; got_intent?: string; score?: number }[];
};

export type EvaluationResult = {
  dataset_version?: string;
  split?: string;
  cases?: number;
  configuration?: Record<string, string | number | null>;
  router?: EvaluationRouterResult;
  variants?: Record<string, EvaluationVariant>;
};

export type Evaluation = {
  id: string;
  dataset?: string;
  status: string;
  result?: EvaluationResult;
};

export type StreamStatus =
  | { stage: "retrieving" }
  | { stage: "generating"; candidates: number }
  | { stage: "verifying" };

export type UserNotificationItem = {
  id: string;
  kind:
    | "approval_pending"
    | "approval_decided"
    | "sla_warning"
    | "run_completed"
    | "run_failed"
    | "delegation_granted"
    | "document_ready"
    | "document_failed"
    | "document_shared"
    | string;
  title: string;
  body: string;
  link_path: string | null;
  entity_type: string | null;
  entity_id: string | null;
  read: boolean;
  read_at: string | null;
  created_at: string;
};

export type NotificationsResponse = {
  unread_count: number;
  items: UserNotificationItem[];
};

export type BackgroundJobItem = {
  id: string;
  kind: "ingest" | "delete" | "workflow" | "purchase" | "evaluate" | string;
  target_id: string;
  status: "queued" | "running" | "succeeded" | "failed" | string;
  stage: string;
  title: string;
  subtitle: string;
  error: string | null;
  attempts: number;
  can_retry: boolean;
  link_path: string | null;
  created_at: string;
  updated_at: string;
};

export type BackgroundJobsResponse = {
  active_count: number;
  items: BackgroundJobItem[];
};

export type ApprovalDelegationItem = {
  id: string;
  delegator_id: string;
  delegator_name: string | null;
  delegate_id: string;
  delegate_name: string | null;
  workflow_id: string | null;
  starts_at: string;
  expires_at: string;
  active: boolean;
  created_at: string;
};

export type HomeSummary = {
  counts: {
    pending_approvals: number;
    my_active_runs: number;
    total_documents: number;
    active_jobs: number;
    unread_notifications: number;
    active_delegations_out: number;
    active_delegations_in: number;
  };
  pending_approvals: {
    approval_id: string;
    run_id: string;
    workflow_id: string;
    request: string;
    requester_name: string;
    department: string;
    expires_at: string;
    created_at: string;
  }[];
  my_recent_runs: {
    id: string;
    workflow_id: string;
    status: string;
    request: string;
    created_at: string;
    updated_at: string;
  }[];
  recent_documents: {
    id: string;
    title: string;
    category: string | null;
    status: string;
    owner_name: string;
    updated_at: string;
  }[];
  recent_conversations: {
    id: string;
    title: string;
    message_count: number;
    updated_at: string;
  }[];
  active_delegations: {
    id: string;
    direction: "outgoing" | "incoming";
    delegator_name: string;
    delegate_name: string;
    workflow_id: string | null;
    starts_at: string;
    expires_at: string;
  }[];
};

export type UserSessionItem = {
  id: string;
  ip_address: string | null;
  started_at: string | null;
  last_access_at: string | null;
  clients: string[];
  is_current: boolean;
};

export type UserSessionsResponse = {
  enabled: boolean;
  current_session_id: string | null;
  items: UserSessionItem[];
};

export type AdminAuditItem = {
  id: string;
  run_id: string;
  workflow_id: string;
  request_snippet: string;
  department: string;
  action: string;
  actor_id: string | null;
  actor_name: string;
  details: Record<string, unknown> | null;
  created_at: string;
};

export type AdminAuditResponse = {
  total: number;
  actions: string[];
  items: AdminAuditItem[];
};

export type AdminSupportFeedbackItem = {
  id: string;
  kind: "bug" | "suggestion" | "question" | string;
  subject: string;
  description: string;
  page_path: string | null;
  status: "open" | "in_progress" | "resolved" | string;
  member_name: string;
  created_at: string;
};

export type AdminAnalyticsResponse = {
  kpis: {
    total_members: number;
    active_members: number;
    total_conversations: number;
    messages_7d: number;
    messages_30d: number;
    feedback_up: number;
    feedback_down: number;
    satisfaction_pct: number | null;
    total_documents: number;
    ready_documents: number;
    failed_documents: number;
    total_runs: number;
    succeeded_runs: number;
    pending_runs: number;
    open_support_feedback: number;
  };
  by_department: {
    department: string;
    members: number;
    documents: number;
    runs: number;
  }[];
  by_workflow: {
    workflow_id: string;
    total: number;
    succeeded: number;
    pending: number;
    failed: number;
  }[];
  support_feedback: AdminSupportFeedbackItem[];
  services_health: {
    name: string;
    status: "ok" | "warn" | "error" | string;
    detail: string;
  }[];
};

export type WorkflowPolicyItem = {
  workflow_id: string;
  enabled: boolean;
  approval_ttl_seconds: number;
  auto_approve_max_cents: number;
  escalation_threshold_cents: number;
  escalation_threshold_vnd: number | null;
  extended_leave_days: number | null;
  max_jit_days: number | null;
  require_two_step_approval: boolean;
  updated_at: string | null;
};

export type WorkspaceSettings = {
  tenant_id: string;
  name: string;
  brand_name: string | null;
  brand_tagline: string | null;
  maintenance_notice: string | null;
  allow_external_llm: boolean;
};

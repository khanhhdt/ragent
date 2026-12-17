import { QueryClient } from "@tanstack/react-query";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      gcTime: 5 * 60_000,
      retry: 1,
      refetchOnWindowFocus: true,
    },
  },
});

export const queryKeys = {
  profile: ["profile"] as const,
  approvals: (status: "pending" | "decided") => ["approvals", status] as const,
  conversations: ["conversations"] as const,
  conversationsSearch: (q: string) => ["conversations", q] as const,
  conversation: (id: string) => ["conversation", id] as const,
  documents: (params: { offset: number; q: string; status: string; bookmarked?: boolean }) =>
    ["documents", params] as const,
  documentsAll: ["documents"] as const,
  documentsSummary: ["documents", "summary"] as const,
  documentsFacets: ["documents", "facets"] as const,
  documentVersions: (id: string) => ["documents", id, "versions"] as const,
  directory: ["directory"] as const,
  membersAdmin: ["members", "admin"] as const,
  agentWorkflows: ["agent", "workflows"] as const,
  agentCatalog: ["agent", "catalog"] as const,
  agentReadyDocs: ["agent", "readyDocs"] as const,
  agentRuns: ["agent", "runs"] as const,
  agentReconciliation: ["agent", "reconciliation"] as const,
  agentDelegations: ["agent", "delegations"] as const,
  agentPolicies: ["agent", "policies"] as const,
  mySessions: ["me", "sessions"] as const,
  adminAudit: (params: Record<string, string | number>) => ["admin", "audit", params] as const,
  adminAnalytics: ["admin", "analytics"] as const,
  adminSettings: ["admin", "settings"] as const,
  notifications: ["notifications"] as const,
  backgroundJobs: ["jobs"] as const,
  homeSummary: ["home", "summary"] as const,
  evalDatasets: ["eval", "datasets"] as const,
  evalFeedback: (rating: "all" | "down" | "up") => ["eval", "feedback", rating] as const,
};

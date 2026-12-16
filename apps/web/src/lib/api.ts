import Keycloak from "keycloak-js";
import type { Answer, QueryFilters, StreamStatus } from "./types";

export let auth: Keycloak;

export const LOGOUT_BROADCAST_KEY = "ragent-logout-at";

type SessionExpiredListener = (reason?: string) => void;
const sessionExpiredListeners = new Set<SessionExpiredListener>();

export function subscribeSessionExpired(listener: SessionExpiredListener): () => void {
  sessionExpiredListeners.add(listener);
  return () => {
    sessionExpiredListeners.delete(listener);
  };
}

export function notifySessionExpired(reason = "Phiên đăng nhập đã hết hạn hoặc bị thu hồi. Vui lòng đăng nhập lại.") {
  for (const listener of sessionExpiredListeners) {
    listener(reason);
  }
}

export async function logoutSession() {
  try {
    localStorage.setItem(LOGOUT_BROADCAST_KEY, String(Date.now()));
  } catch {
    // Ignore storage quota / privacy mode errors
  }
  if (auth) {
    await auth.logout();
  }
}

export function parseOidcProviderConfig(
  rawProvider: string,
  fallbackClientId: string,
): { issuer: string; clientId: string } {
  if (!rawProvider || rawProvider.trimStart().startsWith("<")) {
    return { issuer: "", clientId: fallbackClientId };
  }
  const [configuredIssuer = "", configuredClient = ""] = rawProvider.split("\n");
  return {
    issuer: configuredIssuer.trim(),
    clientId: configuredClient.trim() || fallbackClientId,
  };
}

export async function initializeAuth() {
  let url = import.meta.env.VITE_OIDC_URL || "http://localhost:8080";
  let issuer = import.meta.env.VITE_OIDC_ISSUER || "";
  let clientId = import.meta.env.VITE_OIDC_CLIENT_ID || "ragent-web";
  if (!import.meta.env.DEV) {
    const response = await fetch("/app-config/oidc", { cache: "no-store" });
    if (!response.ok) throw new Error("Không đọc được cấu hình đăng nhập.");
    const oidcText = (await response.text()).trim();
    if (!oidcText || oidcText.startsWith("<")) {
      throw new Error("Không đọc được cấu hình đăng nhập SSO từ máy chủ.");
    }
    url = oidcText;
    const provider = await fetch("/app-config/oidc-provider", { cache: "no-store" });
    if (provider.ok) {
      const parsed = parseOidcProviderConfig(await provider.text(), clientId);
      issuer = parsed.issuer;
      clientId = parsed.clientId;
    }
  }
  auth = new Keycloak(issuer ? { oidcProvider: issuer, clientId } : { url, realm: "ragent", clientId });
  auth.onTokenExpired = () => {
    void auth.updateToken(30).catch(() => {
      notifySessionExpired();
    });
  };
  auth.onAuthRefreshError = () => {
    notifySessionExpired();
  };
  auth.onAuthLogout = () => {
    notifySessionExpired("Bạn đã đăng xuất khỏi phiên làm việc.");
  };
  return auth.init({ onLoad: "check-sso", checkLoginIframe: false, pkceMethod: "S256" });
}

async function fetchWithBearer(path: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  headers.set("Authorization", `Bearer ${auth.token}`);
  if (init?.body && typeof init.body === "string") {
    headers.set("Content-Type", "application/json");
  }
  return fetch(path, { cache: "no-store", ...init, headers });
}

async function authorizedFetch(path: string, init?: RequestInit) {
  try {
    await auth.updateToken(30);
  } catch {
    notifySessionExpired();
    throw new Error("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
  }

  let response = await fetchWithBearer(path, init);

  // On 401, attempt one forced token refresh before expiring the session
  if (response.status === 401) {
    try {
      const refreshed = await auth.updateToken(-1);
      if (refreshed) {
        response = await fetchWithBearer(path, init);
      }
    } catch {
      notifySessionExpired();
      throw new Error("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
    }
    if (response.status === 401) {
      notifySessionExpired();
      throw new Error("Phiên đăng nhập không còn hợp lệ. Vui lòng đăng nhập lại.");
    }
  }

  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `Yêu cầu thất bại (${response.status}).`);
  }
  return response;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await authorizedFetch(path, init)).json();
}

export async function apiWithHeaders<T>(path: string, init?: RequestInit): Promise<{ data: T; headers: Headers }> {
  const response = await authorizedFetch(path, init);
  return { data: await response.json(), headers: response.headers };
}

export async function source(path: string): Promise<Blob> {
  return (await authorizedFetch(path)).blob();
}

export function json(method: string, data: unknown): RequestInit {
  return { method, body: JSON.stringify(data) };
}

export async function openSource(path: string, title: string, page: number | null) {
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

export async function streamChat(
  payload: { question: string; conversation_id?: string; filters?: QueryFilters },
  callbacks: {
    onStatus?: (status: StreamStatus) => void;
    onDelta?: (delta: { text: string; reset?: boolean }) => void;
    onResult: (answer: Answer) => void;
  },
  signal?: AbortSignal,
): Promise<Answer> {
  const response = await authorizedFetch("/v1/chat/stream", {
    method: "POST",
    body: JSON.stringify(payload),
    headers: { Accept: "text/event-stream" },
    signal,
  });

  if (!response.body) {
    throw new Error("Trình duyệt không hỗ trợ đọc luồng phản hồi.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalAnswer: Answer | null = null;

  const processBlock = (block: string) => {
    const lines = block.split("\n");
    let eventName = "";
    const dataLines: string[] = [];
    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!eventName || dataLines.length === 0) return;
    const data = JSON.parse(dataLines.join("\n"));
    if (eventName === "status") {
      callbacks.onStatus?.(data as StreamStatus);
    } else if (eventName === "delta") {
      callbacks.onDelta?.(data as { text: string; reset?: boolean });
    } else if (eventName === "result") {
      finalAnswer = data as Answer;
      callbacks.onResult(finalAnswer);
    } else if (eventName === "error") {
      throw new Error(typeof data.detail === "string" ? data.detail : "Không thể xử lý câu hỏi.");
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let separatorIndex = buffer.indexOf("\n\n");
    while (separatorIndex !== -1) {
      const block = buffer.slice(0, separatorIndex).trim();
      buffer = buffer.slice(separatorIndex + 2);
      if (block) processBlock(block);
      separatorIndex = buffer.indexOf("\n\n");
    }
  }
  const remainder = buffer.trim();
  if (remainder) processBlock(remainder);

  if (!finalAnswer) {
    throw new Error("Luồng phản hồi kết thúc trước khi nhận được câu trả lời.");
  }
  return finalAnswer;
}

import Keycloak from "keycloak-js";

export let auth: Keycloak;

export async function initializeAuth() {
  let url = import.meta.env.VITE_OIDC_URL || "http://localhost:8080";
  let issuer = import.meta.env.VITE_OIDC_ISSUER || "";
  let clientId = import.meta.env.VITE_OIDC_CLIENT_ID || "ragent-web";
  if (!import.meta.env.DEV) {
    const response = await fetch("/app-config/oidc", { cache: "no-store" });
    if (!response.ok) throw new Error("Không đọc được cấu hình đăng nhập.");
    url = (await response.text()).trim();
    const provider = await fetch("/app-config/oidc-provider", { cache: "no-store" });
    if (provider.ok) {
      const [configuredIssuer, configuredClient] = (await provider.text()).split("\n");
      issuer = configuredIssuer.trim();
      clientId = configuredClient?.trim() || clientId;
    }
  }
  auth = new Keycloak(issuer ? { oidcProvider: issuer, clientId } : { url, realm: "ragent", clientId });
  return auth.init({ onLoad: "check-sso", checkLoginIframe: false, pkceMethod: "S256" });
}

async function authorizedFetch(path: string, init?: RequestInit) {
  await auth.updateToken(30);
  const headers = new Headers(init?.headers);
  headers.set("Authorization", `Bearer ${auth.token}`);
  if (init?.body && typeof init.body === "string") headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `Yêu cầu thất bại (${response.status}).`);
  }
  return response;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await authorizedFetch(path, init)).json();
}

export async function source(path: string) {
  return (await authorizedFetch(path)).blob();
}

export function json(method: string, data: unknown): RequestInit {
  return { method, body: JSON.stringify(data) };
}

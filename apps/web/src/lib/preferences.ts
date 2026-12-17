export type DensityMode = "comfortable" | "compact";
export type DefaultRoute = "/home" | "/ask" | "/docs" | "/requests";

const DENSITY_KEY = "ragent-density";
const DEFAULT_ROUTE_KEY = "ragent-default-route";
const ONBOARDING_PREFIX = "ragent-onboarding-seen:";
const DRAFT_PREFIX = "ragent-draft:";

export function readDensity(): DensityMode {
  if (typeof window === "undefined") return "comfortable";
  return localStorage.getItem(DENSITY_KEY) === "compact" ? "compact" : "comfortable";
}

export function applyDensity(mode: DensityMode) {
  if (typeof document === "undefined") return;
  if (mode === "compact") {
    document.documentElement.dataset.density = "compact";
  } else {
    delete document.documentElement.dataset.density;
  }
}

export function saveDensity(mode: DensityMode) {
  if (typeof window !== "undefined") {
    localStorage.setItem(DENSITY_KEY, mode);
  }
  applyDensity(mode);
}

export function readDefaultRoute(): DefaultRoute {
  if (typeof window === "undefined") return "/home";
  const saved = localStorage.getItem(DEFAULT_ROUTE_KEY);
  if (saved === "/home" || saved === "/ask" || saved === "/docs" || saved === "/requests") {
    return saved;
  }
  return "/home";
}

export function saveDefaultRoute(route: DefaultRoute) {
  if (typeof window !== "undefined") {
    localStorage.setItem(DEFAULT_ROUTE_KEY, route);
  }
}

export function hasSeenOnboarding(memberId: string): boolean {
  if (typeof window === "undefined" || !memberId) return true;
  return localStorage.getItem(`${ONBOARDING_PREFIX}${memberId}`) === "1";
}

export function markOnboardingSeen(memberId: string) {
  if (typeof window === "undefined" || !memberId) return;
  localStorage.setItem(`${ONBOARDING_PREFIX}${memberId}`, "1");
}

export function readDraft(key: string): string {
  if (typeof window === "undefined") return "";
  try {
    return localStorage.getItem(`${DRAFT_PREFIX}${key}`) || "";
  } catch {
    return "";
  }
}

export function writeDraft(key: string, value: string) {
  if (typeof window === "undefined") return;
  try {
    if (value.trim()) {
      localStorage.setItem(`${DRAFT_PREFIX}${key}`, value);
    } else {
      localStorage.removeItem(`${DRAFT_PREFIX}${key}`);
    }
  } catch {
    // ignore quota errors
  }
}

export function clearDraft(key: string) {
  if (typeof window === "undefined") return;
  try {
    localStorage.removeItem(`${DRAFT_PREFIX}${key}`);
  } catch {
    // ignore
  }
}

export function readJsonDraft<T>(key: string, fallback: T): T {
  if (typeof window === "undefined") return fallback;
  try {
    const raw = localStorage.getItem(`${DRAFT_PREFIX}${key}`);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeJsonDraft(key: string, value: unknown) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(`${DRAFT_PREFIX}${key}`, JSON.stringify(value));
  } catch {
    // ignore
  }
}

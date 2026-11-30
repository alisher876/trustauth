// Calls to the backend (docs/interface.md §7). The browser calls /api/...; Vite forwards it to FastAPI.

import { lightHint } from "./light";

export type FactorName = "password" | "passkey" | "phone_approval" | "face" | "keystroke";

export type Challenge = Record<string, unknown>;

export type Step = { factor: FactorName; challenge: Challenge };

export type LoginStart = { login_id: string; factors: FactorName[]; next: Step };

export type VerifyResponse =
  | { status: "next"; next: Step }
  | { status: "retry"; next: Step; reason: "rejected" | "replaced" }
  | { status: "authenticated"; session: string }
  | { status: "denied" };

export type LoginEntry = {
  login_id: string;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  status: "in_progress" | "authenticated" | "denied" | "abandoned";
  user_id: string | null;
  username: string | null;
  risk: { level: "low" | "medium" | "high"; points: number; reasons: string[] };
  selection: {
    selector: string; plan: FactorName[]; spare: FactorName[]; scores: Partial<Record<FactorName, number>>;
    k?: number; usable?: FactorName[]; ms?: number; trust_table?: string;
    details?: Partial<Record<FactorName, {
      trust: number; condition: string; fit: number; fit_reason: string;
      penalty: number; used_recently: number; recent_logins: number; score: number;
    }>>;
  };
  passed: FactorName[];
  failed: FactorName[];
  context: Record<string, unknown>;
  attempts: {
    time: string; factor: FactorName; accepted: boolean; score: number; error: string | null;
    duration_ms: number; condition: string; observed: Record<string, unknown>; label: string | null;
  }[];
};

export type StudyLabel = { is_genuine: boolean; attack_type: string | null; study_session_id: string };

export type EnrollResult = { done: boolean; remaining: number | null; reason: string | null };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data);
    throw new ApiError(response.status, detail || `HTTP ${response.status}`);
  }
  const type = response.headers.get("content-type") ?? "";
  return (type.includes("application/json") ? response.json() : response.text()) as Promise<T>;
}

const bearer = (session: string) => ({ Authorization: `Bearer ${session}` });

/** What the browser can do and sees; the engine uses it to choose the factors (interface §3). */
export async function clientInfo(measureLight = false) {
  let hasCamera = false;
  try {
    // Lists devices without asking for camera permission (labels stay empty, which is fine here).
    const devices = (await navigator.mediaDevices?.enumerateDevices()) ?? [];
    hasCamera = devices.some((d) => d.kind === "videoinput");
  } catch {
    hasCamera = false;
  }
  const light_hint = measureLight && hasCamera ? await lightHint() : null;
  return { has_camera: hasCamera, webauthn_supported: "PublicKeyCredential" in window, light_hint };
}

export const api = {
  register: (username: string) => call<{ user_id: string; session: string }>("POST", "/auth/register", { username }),
  me: (session: string) => call<{ user_id: string; username: string }>("GET", "/auth/me", undefined, bearer(session)),
  enrollStart: (factor: FactorName, session: string) =>
    call<Challenge>("POST", `/auth/enroll/${factor}/start`, { client: {} }, bearer(session)),
  enrollFinish: (factor: FactorName, session: string, payload: Record<string, unknown>) =>
    call<EnrollResult>("POST", `/auth/enroll/${factor}/finish`, { payload }, bearer(session)),
  loginStart: async (username: string) =>
    call<LoginStart>("POST", "/auth/login/start", { username, client: await clientInfo(true) }),
  verify: (loginId: string, factor: FactorName, payload: Record<string, unknown>) =>
    call<VerifyResponse>("POST", `/auth/login/${loginId}/verify`, { factor, payload }),
  myFactors: (session: string) =>
    call<{ factors: { factor: FactorName; enrolled: boolean }[] }>("GET", "/auth/me/factors", undefined, bearer(session)),
  logout: (session: string) => call<string>("POST", "/auth/logout", undefined, bearer(session)),
  adminLogins: (adminToken: string, limit = 100) =>
    call<{ logins: LoginEntry[] }>("GET", `/admin/logins?limit=${limit}`, undefined, { "X-Admin-Token": adminToken }),
  studyLabel: (adminToken: string) =>
    call<{ label: StudyLabel | null }>("GET", "/admin/study-label", undefined, { "X-Admin-Token": adminToken }),
  setStudyLabel: (adminToken: string, label: StudyLabel | null) =>
    label
      ? call<{ label: StudyLabel }>("PUT", "/admin/study-label", label, { "X-Admin-Token": adminToken })
      : call<{ label: null }>("DELETE", "/admin/study-label", undefined, { "X-Admin-Token": adminToken }),
  attemptsCsv: (adminToken: string) => call<string>("GET", "/admin/attempts.csv", undefined, { "X-Admin-Token": adminToken }),
};

/** Minimal CSV parser for the attempt export: quoted fields may contain commas, quotes ("") and newlines. */
export function parseCsv(text: string): Record<string, string>[] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        field += '"';
        i++;
      } else if (c === '"') {
        quoted = false;
      } else {
        field += c;
      }
    } else if (c === '"') {
      quoted = true;
    } else if (c === ",") {
      row.push(field);
      field = "";
    } else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += c;
    }
  }
  if (field || row.length) {
    row.push(field);
    rows.push(row);
  }
  const [header, ...data] = rows.filter((r) => r.length > 1 || r[0] !== "");
  if (!header) return [];
  return data.map((r) => Object.fromEntries(header.map((name, i) => [name, r[i] ?? ""])));
}

import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, type FactorName, type LoginEntry, type StudyLabel } from "./api";
import { FACTORS } from "./factors";

/**
 * Admin page: every login, newest first. One row per login (status, user, risk, factors), and on click:
 * WHY (risk signs and the selection engine's score for every candidate), the ENVIRONMENT (LoginContext)
 * and every factor attempt. Needs the admin token (ADMIN_TOKEN in .env), kept for this tab only.
 */

const STATUS_TEXT: Record<LoginEntry["status"], string> = {
  authenticated: "Signed in",
  denied: "Denied",
  in_progress: "In progress",
  abandoned: "Abandoned",
};

const REASON_TEXT: Record<string, [string, number]> = {
  new_device: ["New device (no device cookie for this user)", 2],
  unknown_network: ["Unknown network (IP never used in a successful sign-in)", 1],
  night: ["Night time (00:00–05:59)", 1],
  some_failures: ["1–2 failed passwords in the last 15 min", 1],
  many_failures: ["3 or more failed passwords in the last 15 min", 2],
};

const SELECTOR_TEXT: Record<string, string> = {
  adaptive: "Adaptive: random choice weighted by trust × context fit − repetition penalty, preferring different categories",
  fixed: "Fixed: always the same order (baseline)",
  random: "Random: any usable factors, ignoring trust (baseline)",
  greedy: "Greedy: always the highest trust × fit (baseline)",
};

const ERROR_TEXT: Record<string, string> = {
  not_enrolled: "not set up", unavailable: "could not run", timeout: "timed out", cancelled: "cancelled",
  bad_payload: "bad request", internal: "server error",
};

function readToken() {
  try { return sessionStorage.getItem("ta_admin_token") ?? ""; } catch { return ""; }
}
function saveToken(value: string) {
  try { sessionStorage.setItem("ta_admin_token", value); } catch { /* not remembered */ }
}

const time = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" });
const seconds = (ms: number | null) => (ms === null ? "–" : `${(ms / 1000).toFixed(1)} s`);

export default function Admin() {
  const [token, setToken] = useState(readToken);
  const [connected, setConnected] = useState(false);
  const [logins, setLogins] = useState<LoginEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [auto, setAuto] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const [status, setStatus] = useState("all");
  const [risk, setRisk] = useState("all");
  const [search, setSearch] = useState("");
  const [updated, setUpdated] = useState<Date | null>(null);

  const load = useCallback(async (t = token) => {
    try {
      const data = await api.adminLogins(t, 200);
      setLogins(data.logins);
      setConnected(true);
      setError(null);
      setUpdated(new Date());
      saveToken(t);
    } catch (e) {
      setConnected(false);
      setError(e instanceof ApiError && e.status === 403 ? "Wrong admin token." :
               e instanceof ApiError && e.status === 503 ? "Admin is switched off: set ADMIN_TOKEN in .env and restart the backend." :
               String(e));
    }
  }, [token]);

  useEffect(() => { if (token) load(token); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!connected || !auto) return;
    const timer = setInterval(() => load(), 5000);
    return () => clearInterval(timer);
  }, [connected, auto, load]);

  const shown = useMemo(() => logins.filter((l) =>
    (status === "all" || l.status === status) && (risk === "all" || l.risk.level === risk) &&
    (!search || (l.username ?? "(unknown username)").includes(search.toLowerCase()))), [logins, status, risk, search]);

  if (!connected) {
    return (
      <form className="card" onSubmit={(e) => { e.preventDefault(); load(); }}>
        <h2>Admin</h2>
        <p className="muted">Every sign-in: its result, which methods were chosen and why, and the environment.</p>
        <label>
          Admin token
          <input type="password" value={token} onChange={(e) => setToken(e.target.value)} required autoFocus />
          <small className="muted">The ADMIN_TOKEN value from the .env file.</small>
        </label>
        <button className="primary" disabled={!token}>Open admin page</button>
        {error && <p className="error">{error}</p>}
      </form>
    );
  }

  const count = (s: string) => logins.filter((l) => l.status === s).length;
  const riskCount = (r: string) => logins.filter((l) => l.risk.level === r).length;
  return (
    <div className="card wide admin">
      <div className="card-head">
        <h2>Sign-ins</h2>
        <span className="muted small">
          {updated && `Updated ${updated.toLocaleTimeString()}`} ·{" "}
          <label className="inline"><input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> auto-refresh</label>{" "}
          · <button className="link small" onClick={() => load()}>Refresh</button>
        </span>
      </div>

      <div className="tiles">
        <Tile label="Sign-ins (last 200)" value={logins.length} />
        <Tile label="Signed in" value={count("authenticated")} tone="low" />
        <Tile label="Denied" value={count("denied")} tone="high" />
        <Tile label="Abandoned / open" value={count("abandoned") + count("in_progress")} />
        <Tile label="Risk low / medium / high" value={`${riskCount("low")} / ${riskCount("medium")} / ${riskCount("high")}`} />
      </div>

      <div className="row filters">
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="all">All results</option>
          {Object.entries(STATUS_TEXT).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
        <select value={risk} onChange={(e) => setRisk(e.target.value)} aria-label="Risk">
          <option value="all">All risk levels</option>
          <option value="low">Low risk</option>
          <option value="medium">Medium risk</option>
          <option value="high">High risk</option>
        </select>
        <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search user" />
      </div>

      {shown.length === 0 && <p className="muted">No sign-ins match. Sign in once on the main page and they appear here.</p>}
      <ul className="logins">
        {shown.map((l) => (
          <li key={l.login_id} className={`login ${open === l.login_id ? "open" : ""}`}>
            <button className="login-row" onClick={() => setOpen(open === l.login_id ? null : l.login_id)} aria-expanded={open === l.login_id}>
              <span className="when">{time(l.started_at)}</span>
              <span className="who">{l.username ?? <i>unknown username</i>}</span>
              <span className={`badge status-${l.status}`}>{STATUS_TEXT[l.status]}</span>
              <span className={`badge ${l.risk.level}`}>{l.risk.level} risk · {l.risk.points}</span>
              <span className="factors">
                {l.selection.plan.concat(l.passed.filter((f) => !l.selection.plan.includes(f)))
                  .concat(l.failed.filter((f) => !l.selection.plan.includes(f) && !l.passed.includes(f)))
                  .map((f) => (
                    <span key={f} title={FACTORS[f]?.label}>
                      {FACTORS[f]?.icon ?? "?"}{l.passed.includes(f) ? "✓" : l.failed.includes(f) ? "✗" : ""}
                    </span>
                  ))}
              </span>
              <span className="device">{l.context.device_type === "phone" ? "📱" : "💻"} {String(l.context.browser ?? "")}</span>
            </button>
            {open === l.login_id && <Details login={l} />}
          </li>
        ))}
      </ul>

      <StudyLabelPanel token={token} />
      <p className="muted small">
        For the Trust Lab: <button className="link small" onClick={async () => {
          const csv = await api.attemptsCsv(token);
          const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
          Object.assign(document.createElement("a"), { href: url, download: "attempts.csv" }).click();
          URL.revokeObjectURL(url);
        }}>download the attempt log (CSV)</button>
      </p>
    </div>
  );
}

function Tile({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return <div className={`tile ${tone ?? ""}`}><b>{value}</b><small>{label}</small></div>;
}

function Details({ login: l }: { login: LoginEntry }) {
  const c = l.context;
  // Adaptive / greedy log a score per candidate; for fixed / random the details still explain each one.
  const scoreSource = Object.keys(l.selection.scores ?? {}).length
    ? l.selection.scores
    : Object.fromEntries(Object.entries(l.selection.details ?? {}).map(([f, d]) => [f, d!.score]));
  const candidates = Object.entries(scoreSource).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0)) as [FactorName, number][];
  const notUsable = (["password", "passkey", "face", "phone_approval"] as FactorName[])
    .filter((f) => l.selection.usable && !l.selection.usable.includes(f));
  return (
    <div className="details">
      <section>
        <h4>Why this risk level: {l.risk.level} ({l.risk.points} points)</h4>
        {l.risk.reasons.length === 0
          ? <p className="muted small">No warning signs: known device, known network, daytime, no failed passwords.</p>
          : <ul className="reasons">{l.risk.reasons.map((r) => (
              <li key={r}><span>{REASON_TEXT[r]?.[0] ?? r}</span><b>+{REASON_TEXT[r]?.[1] ?? "?"}</b></li>))}</ul>}
        <p className="muted small">0–1 points = low (1 method), 2–3 = medium (2), 4+ = high (3). Asked for: {l.selection.k ?? l.selection.plan.length}.</p>
      </section>

      <section>
        <h4>Why these methods</h4>
        <p className="small">{SELECTOR_TEXT[l.selection.selector] ?? l.selection.selector}</p>
        {candidates.length > 0 && (
          <div className="table-scroll">
            <table className="scores">
              <thead>
                <tr><th>Method</th><th title="from the Trust Lab's table, for this condition">Trust</th>
                  <th title="how well the method suits this environment">× Environment fit</th>
                  <th title="lower if this method was used in the user's recent sign-ins">− Repeat penalty</th>
                  <th>= Score</th><th></th><th>Result</th></tr>
              </thead>
              <tbody>
                {candidates.map(([f, score]) => {
                  const d = l.selection.details?.[f];
                  return (
                    <tr key={f} className={l.selection.plan.includes(f) ? "chosen" : ""}>
                      <td>{FACTORS[f]?.icon} {FACTORS[f]?.label ?? f}</td>
                      <td>{d ? <>{d.trust.toFixed(2)}<small className="muted"> {d.condition}</small></> : "–"}</td>
                      <td>{d ? <>{d.fit.toFixed(1)}<small className={d.fit < 1 ? "warn-text" : "muted"}> {d.fit_reason}</small></> : "–"}</td>
                      <td>{d ? <>{d.penalty.toFixed(2)}<small className="muted"> {d.recent_logins ? `used in ${d.used_recently} of last ${d.recent_logins}` : "no history"}</small></> : "–"}</td>
                      <td><b>{score.toFixed(2)}</b></td>
                      <td className="bar-cell"><span className="bar" style={{ width: `${Math.min(100, score * 100)}%` }} /></td>
                      <td>{l.selection.plan.includes(f) ? "chosen" : l.selection.spare?.includes(f) ? "spare" : ""}
                        {l.passed.includes(f) ? " · passed ✓" : l.failed.includes(f) ? " · failed ✗" : ""}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {notUsable.length > 0 && (
          <p className="muted small">Not usable here (not set up, or no camera / WebAuthn): {notUsable.map((f) => FACTORS[f].label).join(", ")}.</p>
        )}
        <p className="muted small">
          Score = trust (table {l.selection.trust_table ?? "?"}) × context fit − repetition penalty · chosen in {l.selection.ms ?? "?"} ms
        </p>
      </section>

      <section>
        <h4>Environment</h4>
        <dl className="env">
          <dt>Device</dt><dd>{String(c.device_type)} · {String(c.browser)}</dd>
          <dt>IP address</dt><dd>{String(c.ip)}</dd>
          <dt>Network</dt><dd>{c.network === "known" ? "known (signed in from here before)" : "unknown"}</dd>
          <dt>Device cookie</dt><dd>{c.known_device ? "known device" : "new device"}</dd>
          <dt>Time</dt><dd>{String(c.hour)}:00 (Tashkent)</dd>
          <dt>Camera / WebAuthn</dt><dd>{c.has_camera ? "camera" : "no camera"} · {c.webauthn_supported ? "WebAuthn" : "no WebAuthn"}</dd>
          <dt>Light</dt><dd>{String(c.light ?? c.light_hint ?? "not measured")}{c.light ? " (measured by face)" : c.light_hint ? " (browser hint)" : ""}</dd>
          <dt>Failed passwords (15 min)</dt><dd>{String(c.recent_failures ?? 0)}</dd>
          <dt>Condition</dt><dd>{`${c.device_type}_${c.light ?? c.light_hint ?? "normal"}`}</dd>
        </dl>
      </section>

      <section>
        <h4>Attempts ({l.attempts.length}) · total {seconds(l.duration_ms)}</h4>
        {l.attempts.length === 0
          ? <p className="muted small">{l.user_id ? "No method was answered." : "Unknown username: the decoy methods are never logged."}</p>
          : (
            <table className="attempts">
              <thead><tr><th>Time</th><th>Method</th><th>Result</th><th>Score</th><th>Took</th><th>Observed</th><th>Label</th></tr></thead>
              <tbody>
                {l.attempts.map((a, i) => (
                  <tr key={i}>
                    <td>{new Date(a.time).toLocaleTimeString()}</td>
                    <td>{FACTORS[a.factor]?.icon} {FACTORS[a.factor]?.label ?? a.factor}</td>
                    <td className={a.accepted ? "success" : "error"}>
                      {a.accepted ? "accepted" : a.error ? `error: ${ERROR_TEXT[a.error] ?? a.error}` : "rejected"}
                    </td>
                    <td>{a.score.toFixed(2)}</td>
                    <td>{seconds(a.duration_ms)}</td>
                    <td>{Object.entries(a.observed).map(([k, v]) => `${k}: ${String(v)}`).join(", ") || "–"}</td>
                    <td>{a.label ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </section>
    </div>
  );
}

/** Study label (interface §9): set BEFORE a block of study attempts; copied into every attempt row. */
function StudyLabelPanel({ token }: { token: string }) {
  const [label, setLabel] = useState<StudyLabel | null>(null);
  const [form, setForm] = useState<StudyLabel>({ is_genuine: true, attack_type: null, study_session_id: "" });
  const [error, setError] = useState<string | null>(null);

  useEffect(() => { api.studyLabel(token).then((r) => setLabel(r.label)).catch(() => undefined); }, [token]);

  async function apply(next: StudyLabel | null) {
    try {
      setLabel((await api.setStudyLabel(token, next)).label);
      setError(null);
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <details className="study">
      <summary>Study label: <b>{label ? `${label.study_session_id} · ${label.is_genuine ? "genuine" : label.attack_type ?? "imposter"}` : "off (normal use)"}</b></summary>
      <form className="row" onSubmit={(e) => { e.preventDefault(); apply(form); }}>
        <input value={form.study_session_id} onChange={(e) => setForm({ ...form, study_session_id: e.target.value })} placeholder="Session, e.g. S07" required maxLength={40} />
        <select value={form.is_genuine ? "genuine" : form.attack_type ?? "imposter"}
                onChange={(e) => setForm({ ...form, is_genuine: e.target.value === "genuine",
                  attack_type: ["genuine", "imposter"].includes(e.target.value) ? null : e.target.value })}>
          <option value="genuine">genuine</option>
          <option value="imposter">imposter</option>
          {["printed_photo", "screen_replay", "qr_relay", "mfa_fatigue", "credential_stuffing", "imposter_typing", "passkey_phishing"]
            .map((a) => <option key={a} value={a}>attack: {a}</option>)}
        </select>
        <button className="primary">Set label</button>
        {label && <button type="button" onClick={() => apply(null)}>Clear</button>}
      </form>
      {error && <p className="error">{error}</p>}
    </details>
  );
}

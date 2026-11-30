import { useEffect, useState } from "react";
import { api, type EnrollResult } from "./api";

const REASONS: Record<string, string> = {
  leaked: "This password appears in known data leaks. Please choose another one.",
  too_short: "This password is too short.",
  too_long: "This password is too long.",
  bad_payload: "Something went wrong. Please try again.",
};

/** Set or change the password (enroll start -> rules; enroll finish -> argon2 hash on the server). */
export default function PasswordSetup({ session, onDone, submitLabel = "Save password" }:
  { session: string; onDone: (result: EnrollResult) => void; submitLabel?: string }) {
  const [rules, setRules] = useState<{ min_length: number; max_length: number }>({ min_length: 8, max_length: 128 });
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.enrollStart("password", session)
      .then((r) => { if (typeof r.min_length === "number") setRules(r as typeof rules); })
      .catch(() => undefined);
  }, [session]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (password !== repeat) return setError("The two passwords are not the same.");
    setBusy(true);
    setError(null);
    try {
      const result = await api.enrollFinish("password", session, { password });
      if (result.done) onDone(result);
      else setError(REASONS[result.reason ?? ""] ?? `Not accepted (${result.reason}).`);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save}>
      <label>
        Password
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password"
               autoFocus required minLength={rules.min_length} maxLength={rules.max_length} />
        <small className="muted">At least {rules.min_length} characters. Long passphrases are best; leaked passwords are refused.</small>
      </label>
      <label>
        Repeat password
        <input type="password" value={repeat} onChange={(e) => setRepeat(e.target.value)} autoComplete="new-password" required />
      </label>
      <button className="primary" disabled={busy || password.length < rules.min_length || !repeat}>
        {busy ? "Saving…" : submitLabel}
      </button>
      {error && <p className="error">{error}</p>}
    </form>
  );
}

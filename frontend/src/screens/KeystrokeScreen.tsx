// Keystroke rhythm (M3, week 8): enrollment screen. The user types their password 10 times; each typing is
// checked on the server (right password, no corrections, same number of keys) and stored as timings only
// (backend/app/factors/keystroke/factor.py). There is no LoginScreen: at login the timings ride along
// with the password screen (Login.tsx, interface §6.3).
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useKeystrokeCapture } from "./keystroke";
import type { EnrollScreenProps } from "./types";

export const factor = "keystroke";

const NEEDED = 10;

// Why a typing was not counted, in words for the user (reasons from KeystrokeFactor.enroll_finish).
const REASONS: Record<string, string> = {
  wrong_password: "That is not your password. Type your current password.",
  retype: "A correction (Backspace, arrow keys) was used. Please type it again in one go.",
  no_timings: "No typing was recorded (pasted or filled in by a password manager). Please type it.",
  different_length: "That typing had a different number of keys than the first one. Please type it again.",
  bad_payload: "Something went wrong. Please type it again.",
};

export function EnrollScreen({ session, onDone }: EnrollScreenProps) {
  const [password, setPassword] = useState("");
  const [remaining, setRemaining] = useState(NEEDED);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const typing = useKeystrokeCapture();
  const input = useRef<HTMLInputElement>(null);
  const enrollment = useRef<{ session: string; request: ReturnType<typeof api.enrollStart> } | null>(null);

  useEffect(() => {
    let cancelled = false;
    // A new enrollment replaces the old profile; StrictMode replays must reuse the request.
    if (!enrollment.current || enrollment.current.session !== session) {
      setBusy(true);
      enrollment.current = { session, request: api.enrollStart("keystroke", session) };
    }
    enrollment.current.request
      .then(() => { if (!cancelled) setBusy(false); })
      .catch((error) => {
        if (!cancelled) onDone({ done: false, remaining: null, reason: String(error) });
      });
    return () => { cancelled = true; };
  }, [session]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!busy) input.current?.focus();
  }, [busy]);

  async function submit() {
    setBusy(true);
    try {
      const result = await api.enrollFinish("keystroke", session, { password, ...typing.payload() });
      if (result.done) {
        onDone(result);
        return;
      }
      setRemaining(result.remaining ?? remaining);
      setProblem(result.reason ? REASONS[result.reason] ?? result.reason : null);
    } catch (error) {
      setProblem(String(error));
    } finally {
      setPassword("");
      typing.reset();
      setBusy(false);
    }
  }

  const done = NEEDED - remaining;
  return (
    <form className="challenge" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <p>
        Type your password <b>{NEEDED} times</b>, the way you normally do. TrustAuth learns your typing rhythm
        (how long keys are held and the pauses between them), never the characters.
      </p>
      <progress max={NEEDED} value={done} aria-label="typings recorded" /> <span className="small">{done} of {NEEDED}</span>
      <label>
        Password
        <input ref={input} type="password" value={password} autoComplete="off" required disabled={busy}
               onChange={(e) => { setPassword(e.target.value); if (!e.target.value) typing.reset(); }}
               onKeyDown={typing.onKeyDown} onKeyUp={typing.onKeyUp} onPaste={typing.onPaste} />
      </label>
      {problem && <p className="error small">{problem}</p>}
      <button className="primary" disabled={busy || !password}>{busy ? "Saving…" : "Next"}</button>
    </form>
  );
}

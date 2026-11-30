import { useState } from "react";
import { api, ApiError } from "./api";
import Methods from "./Methods";
import PasswordSetup from "./PasswordSetup";

type Stage = "account" | "password" | "methods" | "done";

const STAGES: { id: Stage; label: string }[] = [
  { id: "account", label: "Username" },
  { id: "password", label: "Password" },
  { id: "methods", label: "More ways to sign in" },
  { id: "done", label: "Done" },
];

/**
 * Sign-up wizard: username -> password -> extra methods (face, passkey) -> done.
 * Registration returns a session (interface §7), so the user can set up methods before signing in.
 * In mock mode every method is simulated, so the password and methods steps are skipped.
 */
export default function Register({ mockMode, onSignIn, onOpenAccount }: {
  mockMode: boolean;
  onSignIn: (username: string) => void; // go to sign-in with this username filled in
  onOpenAccount: (session: string) => void; // already signed in: open the account page
}) {
  const [stage, setStage] = useState<Stage>("account");
  const [username, setUsername] = useState("");
  const [session, setSession] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const name = username.trim().toLowerCase();

  async function create(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const account = await api.register(name);
      setSession(account.session);
      setStage(mockMode ? "done" : "password");
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409 ? "That username is taken. Please choose another one." :
               e instanceof ApiError && e.status === 422 ? "Use 3–32 characters: lowercase letters, digits, '.', '_' or '-'." :
               String(e));
    } finally {
      setBusy(false);
    }
  }

  const current = STAGES.findIndex((s) => s.id === stage);
  return (
    <div className="card">
      <h2>Create account</h2>
      <ol className="wizard" aria-label="Progress">
        {STAGES.map((s, i) => (
          <li key={s.id} className={i < current ? "done" : i === current ? "current" : ""}>{s.label}</li>
        ))}
      </ol>

      {stage === "account" && (
        <form className="stack" onSubmit={create}>
          <label>
            Choose a username
            <input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus required minLength={3}
                   maxLength={32} autoComplete="username" placeholder="e.g. alice" />
            <small className="muted">3–32 characters: lowercase letters, digits, '.', '_' or '-'.</small>
          </label>
          <button className="primary" disabled={busy || name.length < 3}>{busy ? "Creating…" : "Continue"}</button>
          {error && <p className="error">{error}</p>}
        </form>
      )}

      {stage === "password" && session && (
        <>
          <p className="muted">Your password is the method that always works. It is stored only as a secure hash.</p>
          <PasswordSetup session={session} submitLabel="Save and continue" onDone={() => setStage("methods")} />
        </>
      )}

      {stage === "methods" && session && (
        <>
          <p className="muted">
            Add more ways to sign in. The more you set up, the better TrustAuth can choose a strong, convenient
            combination for each login. You can also do this later on your account page.
          </p>
          <Methods session={session} mockMode={mockMode} skip={["password"]} />
          <button className="primary" onClick={() => setStage("done")}>Continue</button>
        </>
      )}

      {stage === "done" && session && (
        <>
          <p className="success">Your account {name} is ready.</p>
          {mockMode && <p className="muted small">Mock mode: every sign-in method is simulated and counts as set up.</p>}
          <p className="muted">Try signing in now: you will see which methods TrustAuth asks for, and why the
            number changes between a new and a known device.</p>
          <div className="row">
            <button className="primary" onClick={() => onSignIn(name)}>Sign in now</button>
            <button onClick={() => onOpenAccount(session)}>Go to my account</button>
          </div>
        </>
      )}
    </div>
  );
}

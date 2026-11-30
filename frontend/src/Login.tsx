import { useEffect, useState } from "react";
import { api, ApiError, type FactorName, type Step, type VerifyResponse } from "./api";
import { FACTORS, isMock } from "./factors";
import { SCREENS } from "./screens/registry";
import { saved } from "./storage";

type StepState = "waiting" | "current" | "passed" | "failed";

/**
 * The login "challenge loop" (interface §7): the server chooses the factors, this screen asks for them
 * one by one and follows the server's answer: next / retry / authenticated / denied.
 */
export default function Login({ onLoggedIn, mockMode, initialUsername = "" }: {
  onLoggedIn: (session: string, username: string, passed: FactorName[]) => void;
  mockMode: boolean;
  initialUsername?: string;
}) {
  const [username, setUsername] = useState(initialUsername || saved.username());
  const [loginId, setLoginId] = useState<string | null>(null);
  const [plan, setPlan] = useState<FactorName[]>([]);
  const [states, setStates] = useState<Record<string, StepState>>({});
  const [step, setStep] = useState<Step | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const name = username.trim().toLowerCase();

  // A check that takes more than 2 s (face on a laptop CPU) gets a "still checking" line.
  useEffect(() => {
    if (!busy) return setSlow(false);
    const timer = setTimeout(() => setSlow(true), 2000);
    return () => clearTimeout(timer);
  }, [busy]);

  async function start(event?: React.FormEvent) {
    event?.preventDefault();
    setBusy(true);
    setError(null);
    setDenied(false);
    setNotice(null);
    try {
      const started = await api.loginStart(name);
      saved.setUsername(name);
      setLoginId(started.login_id);
      setPlan(started.factors);
      setStates(Object.fromEntries(started.factors.map((f, i) => [f, i === 0 ? "current" : "waiting"])));
      setStep(started.next);
    } catch (e) {
      setError(e instanceof ApiError && e.status === 422 ? "None of your sign-in methods can be used on this device." : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function answer(payload: Record<string, unknown>) {
    if (!loginId || !step) return;
    setBusy(true);
    setError(null);
    try {
      follow(step.factor, await api.verify(loginId, step.factor, payload));
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        reset();
        setError("This sign-in took too long and expired. Please start again.");
      } else {
        setError(String(e));
      }
    } finally {
      setBusy(false);
    }
  }

  function follow(answered: FactorName, result: VerifyResponse) {
    if (result.status === "authenticated") {
      const passed = plan.filter((f) => states[f] === "passed").concat(answered);
      onLoggedIn(result.session, name, passed);
    } else if (result.status === "denied") {
      setStates((s) => ({ ...s, [answered]: "failed" }));
      setStep(null);
      setDenied(true);
    } else if (result.status === "next") {
      setStates((s) => ({ ...s, [answered]: "passed", [result.next.factor]: "current" }));
      setStep(result.next);
      setNotice(null);
    } else if (result.reason === "rejected") {
      setStep(result.next);
      setNotice(`${FACTORS[answered].label} did not match. You have one more try.`);
    } else {
      // The factor failed for good; the server replaced it with another one (fallback rule).
      const replacement = result.next.factor;
      setPlan((p) => p.flatMap((f) => (f === answered ? [f, replacement] : [f])));
      setStates((s) => ({ ...s, [answered]: "failed", [replacement]: "current" }));
      setStep(result.next);
      setNotice(`${FACTORS[answered].label} did not work. Let's use ${FACTORS[replacement].label.toLowerCase()} instead.`);
    }
  }

  function reset() {
    setLoginId(null);
    setPlan([]);
    setStates({});
    setStep(null);
    setNotice(null);
    setDenied(false);
  }

  // --- 1. username -----------------------------------------------------------------------------
  if (!loginId) {
    return (
      <form className="card" onSubmit={start}>
        <h2>Sign in</h2>
        <p className="muted">TrustAuth chooses how you sign in, based on how risky this sign-in looks.</p>
        <label>
          Username
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus
                 required minLength={3} maxLength={32} placeholder="e.g. alice" />
        </label>
        <button className="primary" disabled={busy || name.length < 3}>{busy ? "Checking…" : "Continue"}</button>
        {error && <p className="error">{error}</p>}
      </form>
    );
  }

  // --- 2. the factors, one by one ------------------------------------------------------------------
  const active = plan.filter((f) => states[f] !== "failed");
  const position = active.indexOf(step?.factor as FactorName) + 1;
  return (
    <div className="card">
      <div className="card-head">
        <h2>Sign in as {name}</h2>
        <button className="link small" onClick={reset}>Not you?</button>
      </div>
      {!denied && step && (
        <p className="muted">
          {active.length === 1
            ? "This sign-in needs one method."
            : <>Step <b>{position}</b> of <b>{active.length}</b>: this sign-in needs {active.length} methods.</>}
        </p>
      )}
      <ol className="steps">
        {plan.map((factor) => (
          <li key={factor} className={`step ${states[factor] ?? "waiting"}`}>
            <span className="icon" aria-hidden>{FACTORS[factor].icon}</span>
            <span>
              <b>{FACTORS[factor].label}</b>
              <small>{FACTORS[factor].category}</small>
            </span>
            <span className="mark" aria-label={states[factor]}>
              {states[factor] === "passed" ? "✓" : states[factor] === "failed" ? "✗" : ""}
            </span>
          </li>
        ))}
      </ol>

      {notice && <p className="notice">{notice}</p>}
      {step && <Challenge step={step} busy={busy} onAnswer={answer} mockMode={mockMode} key={`${step.factor}-${notice}`} />}
      {busy && slow && <p className="muted small"><span className="spinner" aria-hidden /> Still checking… this can take a few seconds.</p>}

      {denied && (
        <>
          <p className="error">Sign-in was not successful: two methods failed.</p>
          <button className="primary" onClick={() => start()}>Try again</button>
        </>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}

/**
 * One factor's screen. Mock factors get "succeeds" / "fails" buttons to simulate the user. A factor is a
 * mock when the backend runs FACTOR_MODE=mock (from /health), or when its challenge says mock: true
 * (in real mode, factors without a real class yet still run as mocks).
 */
function Challenge({ step, busy, onAnswer, mockMode }:
  { step: Step; busy: boolean; onAnswer: (p: Record<string, unknown>) => void; mockMode: boolean }) {
  const [password, setPassword] = useState("");
  const info = FACTORS[step.factor];
  const simulated = mockMode || isMock(step.challenge);

  if (step.factor === "password" && !simulated) {
    return (
      <form className="challenge" onSubmit={(e) => { e.preventDefault(); onAnswer({ password }); }}>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                 autoComplete="current-password" autoFocus required />
        </label>
        <button className="primary" disabled={busy || !password}>{busy ? "Checking…" : "Continue"}</button>
      </form>
    );
  }

  if (!simulated) {
    // A real factor: its owner's screen from screens/ (face: M2, passkey: M3), if it exists yet.
    // "Use another method" tells the factor it cannot run here (interface §5, client_error); the
    // server then replaces it with the next-best factor, like any other unavailable factor.
    const Screen = SCREENS[step.factor]?.LoginScreen;
    return (
      <div className="challenge">
        {Screen ? <Screen challenge={step.challenge} busy={busy} onAnswer={onAnswer} />
                : <p className="notice">{info.label} has no screen in this version yet.</p>}
        <button className="link small" disabled={busy} onClick={() => onAnswer({ client_error: "NotSupportedError" })}>
          I can't use {info.label.toLowerCase()} right now
        </button>
      </div>
    );
  }

  return (
    <div className="challenge">
      <p>{info.icon} {info.hint}</p>
      <p className="muted small">Simulated method (mock mode): choose what the user does.</p>
      <div className="row">
        <button className="primary" disabled={busy} onClick={() => onAnswer({ mock_accept: true })}>Succeeds</button>
        <button disabled={busy} onClick={() => onAnswer({ mock_accept: false })}>Fails</button>
        {step.factor === "face" && (
          <button disabled={busy} onClick={() => onAnswer({ mock_accept: false, mock_light: "dim" })}>Fails in dim light</button>
        )}
      </div>
    </div>
  );
}

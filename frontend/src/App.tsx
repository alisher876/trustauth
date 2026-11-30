import { useEffect, useState } from "react";
import Account from "./Account";
import Admin from "./Admin";
import { api, type FactorName } from "./api";
import Login from "./Login";
import Register from "./Register";
import { saved } from "./storage";

type View = "signin" | "register" | "account" | "admin";
type Health = { status: string; database: string; redis: string; factor_mode?: "mock" | "real" };
type Me = { username: string; session: string; usedFactors: FactorName[] };

export default function App() {
  const [view, setView] = useState<View>("signin");
  const [health, setHealth] = useState<Health | null>(null);
  const [backendDown, setBackendDown] = useState(false);
  const [me, setMe] = useState<Me | null>(null);
  const [prefill, setPrefill] = useState("");
  const [loginKey, setLoginKey] = useState(0); // a new key = a fresh sign-in form

  useEffect(() => {
    fetch("/api/health")
      .then((res) => (res.ok ? (res.json() as Promise<Health>) : Promise.reject()))
      .then(setHealth)
      .catch(() => setBackendDown(true));
    // Still signed in from before a reload? (the session is kept for this tab only)
    const session = saved.session();
    if (session) {
      api.me(session)
        .then((user) => { setMe({ username: user.username, session, usedFactors: [] }); setView("account"); })
        .catch(() => saved.setSession(null));
    }
  }, []);

  function signedIn(session: string, username: string, usedFactors: FactorName[]) {
    saved.setSession(session);
    setMe({ username, session, usedFactors });
    setView("account");
  }

  async function signOut() {
    if (me) await api.logout(me.session).catch(() => undefined);
    saved.setSession(null);
    setMe(null);
    setLoginKey((k) => k + 1);
    setView("signin");
  }

  function goSignIn(username = "") {
    setPrefill(username);
    setLoginKey((k) => k + 1);
    setView("signin");
  }

  const mockMode = health?.factor_mode === "mock";
  const servicesDown = health && (health.database !== "ok" || health.redis !== "ok");

  return (
    <div className="page">
      <header>
        <button className="brand link" onClick={() => setView(me ? "account" : "signin")}>
          <span className="logo" aria-hidden>◆</span> TrustAuth
          <small>adaptive multi-factor authentication</small>
        </button>
        <nav>
          {me ? (
            <>
              <button className={view === "account" ? "active" : ""} onClick={() => setView("account")}>{me.username}</button>
              <button onClick={signOut}>Sign out</button>
            </>
          ) : (
            <>
              <button className={view === "signin" ? "active" : ""} onClick={() => goSignIn()}>Sign in</button>
              <button className={view === "register" ? "active" : ""} onClick={() => setView("register")}>Create account</button>
            </>
          )}
        </nav>
      </header>

      {backendDown && <p className="error banner">The server cannot be reached. Is the backend running?</p>}
      {servicesDown && <p className="error banner">Server problem: database {health.database}, Redis {health.redis}.</p>}

      <main>
        {view === "signin" && (
          <Login key={loginKey} onLoggedIn={signedIn} mockMode={mockMode} initialUsername={prefill} />
        )}
        {view === "register" && (
          <Register mockMode={mockMode} onSignIn={goSignIn}
                    onOpenAccount={(session) => api.me(session).then((u) => signedIn(session, u.username, []))} />
        )}
        {view === "account" && me && (
          <Account username={me.username} session={me.session} usedFactors={me.usedFactors} mockMode={mockMode} onSignOut={signOut} />
        )}
        {view === "admin" && <Admin />}
      </main>

      <footer className="muted small">
        New Uzbekistan University · Final-year project ·{" "}
        {health ? (mockMode ? "mock factors (simulated)" : "real factors") : "…"} ·{" "}
        <button className="link small" onClick={() => setView(view === "admin" ? (me ? "account" : "signin") : "admin")}>
          {view === "admin" ? "Back" : "Admin"}
        </button>
      </footer>
    </div>
  );
}

import type { FactorName } from "./api";
import { FACTORS } from "./factors";
import Methods from "./Methods";

/** After signing in: how this login was verified, and the user's sign-in methods. */
export default function Account({ username, session, usedFactors, mockMode, onSignOut }: {
  username: string;
  session: string;
  usedFactors: FactorName[]; // passed in this sign-in (empty after a page reload or straight after sign-up)
  mockMode: boolean;
  onSignOut: () => void;
}) {
  return (
    <div className="card">
      <h2>Welcome, {username}</h2>
      {usedFactors.length > 0 && (
        <div className="used">
          <p className="muted small">This sign-in was verified with</p>
          <div className="row">
            {usedFactors.map((f) => <span key={f} className="chip">{FACTORS[f].icon} {FACTORS[f].label} ✓</span>)}
          </div>
        </div>
      )}
      <h3>Your sign-in methods</h3>
      <Methods session={session} mockMode={mockMode} />
      <button onClick={onSignOut}>Sign out</button>
    </div>
  );
}

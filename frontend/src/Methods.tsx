import { useCallback, useEffect, useState } from "react";
import { api, type FactorName } from "./api";
import { FACTORS } from "./factors";
import PasswordSetup from "./PasswordSetup";
import { SCREENS } from "./screens/registry";

type Row = { factor: FactorName; enrolled: boolean };

/** Factors a user can set up from the page: password (here) and every factor with an EnrollScreen. */
function canSetUp(factor: FactorName) {
  return factor === "password" || Boolean(SCREENS[factor]?.EnrollScreen);
}

/**
 * "Your sign-in methods": status of each method and the button to set it up (or add another device /
 * redo it). Used in the sign-up wizard and on the account page.
 */
export default function Methods({ session, mockMode, skip = [] }:
  { session: string; mockMode: boolean; skip?: FactorName[] }) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [open, setOpen] = useState<FactorName | null>(null);
  const [message, setMessage] = useState<{ factor: FactorName; ok: boolean; text: string } | null>(null);

  const load = useCallback(() => {
    api.myFactors(session)
      .then((r) => setRows(r.factors.filter((f) => canSetUp(f.factor) && !skip.includes(f.factor))))
      .catch(() => setRows([]));
  }, [session, skip.join()]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(load, [load]);

  function finished(factor: FactorName, done: boolean, reason?: string | null) {
    setOpen(null);
    setMessage({ factor, ok: done, text: done ? `${FACTORS[factor].label} is set up.` : `Not set up: ${describe(reason)}` });
    load();
  }

  if (mockMode) {
    return <p className="muted small">Mock mode: every sign-in method is simulated and counts as set up.</p>;
  }
  if (rows === null) return <p className="muted">Loading…</p>;

  return (
    <ul className="methods">
      {rows.map(({ factor, enrolled }) => {
        const info = FACTORS[factor];
        const Enroll = SCREENS[factor]?.EnrollScreen;
        const action = !enrolled ? "Set up" : factor === "passkey" ? "Add another device" : factor === "password" ? "Change" : "Set up again";
        return (
          <li key={factor} className="method">
            <div className="method-head">
              <span className="icon" aria-hidden>{info.icon}</span>
              <span className="method-name"><b>{info.label}</b><small>{info.category}</small></span>
              <span className={`badge ${enrolled ? "low" : "none"}`}>{enrolled ? "Set up" : "Not set up"}</span>
              <button className={enrolled ? "" : "primary"} onClick={() => setOpen(open === factor ? null : factor)}>
                {open === factor ? "Close" : action}
              </button>
            </div>
            {open === factor && (
              <div className="method-body">
                {factor === "password"
                  ? <PasswordSetup session={session} submitLabel={enrolled ? "Change password" : "Save password"}
                                   onDone={() => finished("password", true)} />
                  : Enroll && <Enroll session={session} onDone={(r) => finished(factor, r.done, r.reason)} />}
              </div>
            )}
            {message?.factor === factor && <p className={message.ok ? "success" : "error"}>{message.text}</p>}
          </li>
        );
      })}
    </ul>
  );
}

function describe(reason?: string | null) {
  const text: Record<string, string> = {
    too_few_good_frames: "the camera did not get enough clear photos of your face. Use more light and look at the camera.",
    too_dark: "it is too dark. Please find more light.",
    model_unavailable: "face recognition is not installed on the server.",
    cancelled: "the device prompt was closed.",
    expired: "it took too long. Please try again.",
    rejected: "the device's answer was not accepted.",
    already_registered: "this passkey is already registered.",
  };
  return text[reason ?? ""] ?? reason ?? "unknown reason";
}

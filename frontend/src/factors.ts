import type { FactorName } from "./api";

// How each factor is shown on the login screen (category from docs/interface.md §2).
export const FACTORS: Record<FactorName, { label: string; category: string; icon: string; hint: string }> = {
  password: { label: "Password", category: "Something you know", icon: "🔑", hint: "Type your password." },
  passkey: {
    label: "Passkey",
    category: "Something you have",
    icon: "🔐",
    hint: "Confirm with fingerprint, face or PIN on this device.",
  },
  phone_approval: {
    label: "Phone approval",
    category: "Something you have",
    icon: "📱",
    hint: "Scan the QR code with your registered phone and tap Approve.",
  },
  face: { label: "Face", category: "Something you are", icon: "🙂", hint: "Look at the camera and blink once." },
  keystroke: { label: "Typing rhythm", category: "Something you do", icon: "⌨️", hint: "Checked while you type your password." },
};

/** A challenge from a mock factor (FACTOR_MODE=mock): the screen offers "pass" / "fail" buttons instead. */
export const isMock = (challenge: Record<string, unknown>) => challenge.mock === true;

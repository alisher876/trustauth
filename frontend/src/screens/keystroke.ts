// Keystroke capture (M3, week 7): key timings while the user types the password (docs/interface.md §6.3).
//
// What is recorded: for every key, when it went down and when it came up, in milliseconds from the first
// key (performance.now(): precise and not affected by the computer's clock changing).
// What is NOT recorded: which character was typed. Each physical key gets an OPAQUE label (k1, k2, ... in
// the order first pressed), so the password is never sent a second time and never stored. Only special
// keys keep their name (Shift, Backspace, ...), because the server treats them differently
// (backend/app/factors/keystroke/features.py: modifiers skipped, editing keys = retype).
//
// Not recorded: Enter and Tab. Enter submits the form before its key-up arrives (an unfinished key would
// make the sample invalid), and neither is part of the password.
//
// Usage in a password field:
//   const typing = useKeystrokeCapture();
//   <input onKeyDown={typing.onKeyDown} onKeyUp={typing.onKeyUp} onPaste={typing.onPaste} ... />
//   onAnswer({ password, ...typing.payload() });       // adds { keystroke: { events } } if usable
import { useRef } from "react";
import type { KeyboardEvent } from "react";

export type KeyEvent = { key: string; type: "down" | "up"; t: number };

// Keys whose NAME is sent (the server needs to recognise them); every other key gets an opaque label.
const NAMED_KEYS = new Set([
  "Shift", "Control", "Alt", "AltGraph", "Meta", "CapsLock",
  "Backspace", "Delete", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End",
]);
const IGNORED_KEYS = new Set(["Enter", "Tab"]);

export function useKeystrokeCapture() {
  const events = useRef<KeyEvent[]>([]);
  const labels = useRef(new Map<string, string>()); // physical key (e.code) -> "k1", "k2", ...
  const start = useRef<number | null>(null);
  const pasted = useRef(false);

  function record(e: KeyboardEvent, type: "down" | "up") {
    if (IGNORED_KEYS.has(e.key)) return;
    const now = performance.now();
    if (start.current === null) {
      if (type === "up") return; // a key released that was pressed before the field had focus
      start.current = now;
    }
    let key = e.key;
    if (!NAMED_KEYS.has(key)) {
      // e.code names the physical key ("KeyR"), the same for "r" and "R", so down and up always match.
      const code = e.code || e.key;
      if (!labels.current.has(code)) labels.current.set(code, `k${labels.current.size + 1}`);
      key = labels.current.get(code)!;
    }
    events.current.push({ key, type, t: Math.round((now - start.current) * 10) / 10 });
  }

  function reset() {
    events.current = [];
    labels.current = new Map();
    start.current = null;
    pasted.current = false;
  }

  return {
    onKeyDown: (e: KeyboardEvent) => record(e, "down"),
    onKeyUp: (e: KeyboardEvent) => record(e, "up"),
    // A pasted or password-manager-filled password has no typing rhythm: send no timings at all.
    onPaste: () => { pasted.current = true; },
    reset,
    /** The verify payload part: { keystroke: { events } }, or {} when there is nothing usable to send. */
    payload(): { keystroke?: { events: KeyEvent[] } } {
      const downs = events.current.filter((e) => e.type === "down").length;
      if (pasted.current || downs === 0) return {};
      return { keystroke: { events: [...events.current] } };
    },
  };
}

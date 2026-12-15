// Face screens (M2, week 6): camera capture for login and for enrollment.
// Plugs into the login page through screens/registry.ts (see screens/types.ts).
// The browser only captures: frames go to the server as 640x480 JPEG (quality 0.8) data URLs
// (docs/interface.md §6.1) and are never stored. The server does all face processing.
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { EnrollScreenProps, LoginScreenProps } from "./types";

export const factor = "face";

const WIDTH = 640;
const HEIGHT = 480;

/** Opens the front camera into a <video>; reports the browser's error name if that fails. */
function useCamera() {
  const video = useRef<HTMLVideoElement>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stream: MediaStream | null = null;
    let cancelled = false;
    navigator.mediaDevices
      ?.getUserMedia({ video: { width: WIDTH, height: HEIGHT, facingMode: "user" }, audio: false })
      .then((s) => {
        if (cancelled) return s.getTracks().forEach((t) => t.stop());
        stream = s;
        if (video.current) {
          video.current.srcObject = s;
          video.current.onloadedmetadata = () => setReady(true);
        }
      })
      .catch((e: unknown) => setError(e instanceof DOMException ? e.name : "NotSupportedError"));
    if (!navigator.mediaDevices) setError("NotSupportedError");
    // Turn the camera off when the screen closes (the camera light must not stay on).
    return () => {
      cancelled = true;
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  /** Grab `count` frames, `fps` per second, as JPEG data URLs. */
  async function capture(count: number, fps: number, onFrame?: (n: number) => void): Promise<string[]> {
    const canvas = document.createElement("canvas");
    canvas.width = WIDTH;
    canvas.height = HEIGHT;
    const context = canvas.getContext("2d")!;
    const frames: string[] = [];
    for (let i = 0; i < count; i++) {
      context.drawImage(video.current!, 0, 0, WIDTH, HEIGHT);
      frames.push(canvas.toDataURL("image/jpeg", 0.8));
      onFrame?.(i + 1);
      if (i < count - 1) await new Promise((r) => setTimeout(r, 1000 / fps));
    }
    return frames;
  }

  return { video, ready, error, capture };
}

const cameraMessage = (error: string) =>
  error === "NotAllowedError" ? "Camera permission was refused." :
  error === "NotFoundError" ? "No camera was found." : "The camera cannot be used here.";

// --- login -------------------------------------------------------------------------------------------

export function LoginScreen({ challenge, busy, onAnswer }: LoginScreenProps) {
  const { video, ready, error, capture } = useCamera();
  const [taken, setTaken] = useState<number | null>(null);
  const count = Number(challenge.frames_needed ?? 15);
  const fps = Number(challenge.fps ?? 5);

  async function scan() {
    const frames = await capture(count, fps, setTaken);
    setTaken(null);
    onAnswer({ frames, fps });
  }

  if (error) {
    return (
      <>
        <p className="error">{cameraMessage(error)}</p>
        <button disabled={busy} onClick={() => onAnswer({ client_error: error })}>Continue without face</button>
      </>
    );
  }
  return (
    <>
      <p>🙂 Look at the camera{challenge.blink_required ? " and blink once, slowly, while it captures" : ""}.</p>
      <video ref={video} className="camera" autoPlay playsInline muted />
      <button className="primary" disabled={!ready || busy || taken !== null} onClick={scan}>
        {taken !== null ? `Capturing ${taken}/${count}…` : busy ? "Checking…" : "Scan my face"}
      </button>
    </>
  );
}

// --- enrollment ----------------------------------------------------------------------------------------

export function EnrollScreen({ session, onDone }: EnrollScreenProps) {
  const { video, ready, error, capture } = useCamera();
  const [settings, setSettings] = useState<{ frames_needed: number; fps: number; instructions?: string } | null>(null);
  const [status, setStatus] = useState<string | null>(null);

  useEffect(() => {
    api.enrollStart("face", session)
      .then((s) => setSettings(s as { frames_needed: number; fps: number; instructions?: string }))
      .catch((e) => onDone({ done: false, remaining: null, reason: String(e) }));
  }, [session]); // eslint-disable-line react-hooks/exhaustive-deps

  async function enroll() {
    if (!settings) return;
    const frames = await capture(settings.frames_needed, settings.fps, (n) => setStatus(`Capturing ${n}/${settings.frames_needed}…`));
    setStatus("Checking the photos (this can take a little while)…");
    try {
      onDone(await api.enrollFinish("face", session, { frames }));
    } catch (e) {
      onDone({ done: false, remaining: null, reason: String(e) });
    } finally {
      setStatus(null);
    }
  }

  if (error) return <p className="error">{cameraMessage(error)}</p>;
  return (
    <div className="challenge">
      <p>{settings?.instructions ?? "Look at the camera."}</p>
      <video ref={video} className="camera" autoPlay playsInline muted />
      <button className="primary" disabled={!ready || !settings || status !== null} onClick={enroll}>
        {status ?? "Set up face sign-in"}
      </button>
    </div>
  );
}

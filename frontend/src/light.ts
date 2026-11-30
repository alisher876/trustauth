// Light hint for the selection engine (docs/interface.md §3 light_hint, §9 Q7).
//
// When a sign-in starts, the engine wants to know whether the room is dim, because face recognition
// works worse in dim light (engine/selection.py: face's context fit 0.5 in dim light). The browser
// measures one camera frame BEFORE the methods are chosen, but only if the user already allowed the
// camera on this site (e.g. when setting up face): a password-only user is never asked for the camera.
// Anything unexpected -> null ("unknown"), and the sign-in continues as before.

const DIM_BELOW = 70; // mean brightness 0-255; the same starting value as the face factor (DIM_BRIGHTNESS)
const SETTLE_MS = 700; // webcams start dark and adjust their exposure: measure after this
const GIVE_UP_MS = 2000; // never hold the sign-in up longer than this

/** Mean brightness (luma, 0-255) of an RGBA pixel array, using the standard Rec. 601 weights. */
export function meanBrightness(rgba: Uint8ClampedArray): number {
  let sum = 0;
  for (let i = 0; i < rgba.length; i += 4) sum += 0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2];
  return rgba.length ? sum / (rgba.length / 4) : 0;
}

export const lightLabel = (brightness: number): "dim" | "normal" => (brightness < DIM_BELOW ? "dim" : "normal");

async function cameraAllowed(): Promise<boolean> {
  try {
    const status = await navigator.permissions.query({ name: "camera" as PermissionName });
    return status.state === "granted";
  } catch {
    return false; // e.g. Firefox does not support the "camera" permission query: do not ask
  }
}

async function measure(): Promise<"dim" | "normal" | null> {
  if (!navigator.mediaDevices?.getUserMedia || !(await cameraAllowed())) return null;
  const stream = await navigator.mediaDevices.getUserMedia({ video: { width: 320, height: 240, facingMode: "user" }, audio: false });
  try {
    const video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;
    await video.play();
    await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));
    const canvas = document.createElement("canvas");
    canvas.width = 64; // a small copy is enough for an average, and fast
    canvas.height = 48;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) return null;
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return lightLabel(meanBrightness(context.getImageData(0, 0, canvas.width, canvas.height).data));
  } finally {
    stream.getTracks().forEach((track) => track.stop()); // camera off again straight away
  }
}

/** "dim" / "normal" from one camera frame, or null when it cannot (or may not) be measured. */
export async function lightHint(): Promise<"dim" | "normal" | null> {
  const timeout = new Promise<null>((resolve) => setTimeout(() => resolve(null), GIVE_UP_MS));
  try {
    return await Promise.race([measure(), timeout]);
  } catch {
    return null;
  }
}

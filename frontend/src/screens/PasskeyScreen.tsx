// Passkey screens (M3, week 6): log in with a passkey, and add a passkey to the account.
// Plugs into the login page through screens/registry.ts (see screens/types.ts).
// Uses the browser's own WebAuthn API (navigator.credentials), converting between the server's JSON
// (base64url text) and the ArrayBuffers WebAuthn needs, like @simplewebauthn/browser does.
import { useState } from "react";
import { api } from "../api";
import type { EnrollScreenProps, LoginScreenProps } from "./types";

export const factor = "passkey";

type Json = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

function toBytes(base64url: string): Uint8Array {
  const base64 = base64url.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(base64url.length / 4) * 4, "=");
  return Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
}

function toBase64url(buffer: ArrayBuffer | null): string | null {
  if (!buffer) return null;
  return btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** The browser's error name (e.g. NotAllowedError), sent as {client_error} (docs/interface.md §5). */
const errorName = (error: unknown) => (error instanceof DOMException ? error.name : "UnknownError");

// --- login -------------------------------------------------------------------------------------------

export function LoginScreen({ challenge, busy, onAnswer }: LoginScreenProps) {
  const [waiting, setWaiting] = useState(false);
  const options = challenge.options as Json;

  async function usePasskey() {
    setWaiting(true);
    try {
      const credential = (await navigator.credentials.get({
        publicKey: {
          ...options,
          challenge: toBytes(options.challenge),
          allowCredentials: (options.allowCredentials ?? []).map((c: Json) => ({ ...c, id: toBytes(c.id) })),
        },
      })) as PublicKeyCredential;
      const r = credential.response as AuthenticatorAssertionResponse;
      onAnswer({
        credential: {
          id: credential.id,
          rawId: toBase64url(credential.rawId),
          type: credential.type,
          response: {
            clientDataJSON: toBase64url(r.clientDataJSON),
            authenticatorData: toBase64url(r.authenticatorData),
            signature: toBase64url(r.signature),
            userHandle: toBase64url(r.userHandle),
          },
          clientExtensionResults: credential.getClientExtensionResults(),
          authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
        },
      });
    } catch (error) {
      onAnswer({ client_error: errorName(error) });
    } finally {
      setWaiting(false);
    }
  }

  return (
    <>
      <p>🔐 Use the passkey on this device: fingerprint, face or PIN.</p>
      <button className="primary" disabled={busy || waiting} onClick={usePasskey}>
        {waiting ? "Waiting for your device…" : "Use passkey"}
      </button>
    </>
  );
}

// --- enrollment ----------------------------------------------------------------------------------------

export function EnrollScreen({ session, onDone }: EnrollScreenProps) {
  const [busy, setBusy] = useState(false);

  async function addPasskey() {
    setBusy(true);
    try {
      const { options } = (await api.enrollStart("passkey", session)) as { options: Json };
      let payload: Json;
      try {
        const credential = (await navigator.credentials.create({
          publicKey: {
            // rp, pubKeyCredParams, timeout, ... exactly as py_webauthn made them; three fields need bytes
            ...(options as unknown as PublicKeyCredentialCreationOptions),
            challenge: toBytes(options.challenge),
            user: { ...options.user, id: toBytes(options.user.id) },
            excludeCredentials: (options.excludeCredentials ?? []).map((c: Json) => ({ ...c, id: toBytes(c.id) })),
          },
        })) as PublicKeyCredential;
        const r = credential.response as AuthenticatorAttestationResponse;
        payload = {
          credential: {
            id: credential.id,
            rawId: toBase64url(credential.rawId),
            type: credential.type,
            response: {
              clientDataJSON: toBase64url(r.clientDataJSON),
              attestationObject: toBase64url(r.attestationObject),
              transports: r.getTransports ? r.getTransports() : [],
            },
            clientExtensionResults: credential.getClientExtensionResults(),
            authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
          },
        };
      } catch (error) {
        payload = { client_error: errorName(error) };
      }
      onDone(await api.enrollFinish("passkey", session, payload));
    } catch (error) {
      onDone({ done: false, remaining: null, reason: String(error) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="challenge">
      <p>Create a passkey on this device. Your fingerprint, face or PIN never leaves the device.</p>
      <button className="primary" disabled={busy} onClick={addPasskey}>{busy ? "Waiting for your device…" : "Create passkey"}</button>
    </div>
  );
}

"""Real passkey factor. Week 5: registration (enrollment). Week 6: login (start / verify).

Implements the Factor interface (docs/interface.md §4) as designed in passkey/DESIGN.md, with the
py_webauthn library (no custom crypto).

Registration, in short (DESIGN.md §3):
  enroll_start   make a random challenge, remember it in Redis (5 min, single use), return the options
                 the browser passes to navigator.credentials.create()
  enroll_finish  the browser sends back the new credential; py_webauthn checks the challenge, origin,
                 RP ID and the user-verified flag; we store the PUBLIC key and credential ID

Login (DESIGN.md §4):
  start          a new random challenge, remembered in Redis for this login (2 min, single use)
  verify         the device signed the challenge with its private key; py_webauthn checks the signature
                 with the stored public key, the challenge, origin, RP ID, user verification and the
                 sign counter (clone detection); we store the new counter
"""

from __future__ import annotations

import json
import logging
import secrets

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
    WebAuthnException,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.factors.base import EnrollResult, FactorResult, LoginContext
from app.factors.passkey.challenges import LOGIN_TTL_S, REGISTRATION_TTL_S, ChallengeStore
from app.factors.passkey.config import PasskeySettings
from app.factors.passkey.storage import PasskeyStore, SqlPasskeyStore, StoredCredential

logger = logging.getLogger(__name__)

USER_HANDLE_BYTES = 32  # random, so the handle stored on the device says nothing about the user
REGISTRATION_TIMEOUT_MS = 120_000  # how long the browser prompt stays open
LOGIN_TIMEOUT_MS = 60_000
# Browser errors (DOMException names) sent as {"client_error": ...} (interface §5). NotAllowedError is
# both "user closed the prompt" and "timed out"; browsers do not tell them apart (DESIGN.md §6).
CANCELLED_ERRORS = {"NotAllowedError", "AbortError"}
UNAVAILABLE_ERRORS = {"NotSupportedError", "SecurityError", "InvalidStateError"}
KNOWN_TRANSPORTS = {t.value for t in AuthenticatorTransport}


class PasskeyFactor:
    name = "passkey"

    def __init__(self, store: PasskeyStore | None = None, challenges: ChallengeStore | None = None,
                 settings: PasskeySettings | None = None) -> None:
        self.store = store or SqlPasskeyStore()
        self.challenges = challenges or ChallengeStore()
        self.settings = settings or PasskeySettings.from_env()

    async def is_enrolled(self, user_id: str) -> bool:
        return bool(self.store.credentials(user_id))

    def is_available(self, ctx: LoginContext) -> bool:
        return ctx.webauthn_supported  # the browser has navigator.credentials (WebAuthn)

    # --- login (week 6) -----------------------------------------------------------------------------

    async def start(self, user_id: str, ctx: LoginContext) -> dict:
        """Authentication options for @simplewebauthn/browser startAuthentication() / credentials.get().

        allowCredentials is left EMPTY on purpose (week 6 decision, DESIGN.md §4): the browser then
        offers this site's passkeys itself (new registrations require discoverable credentials). Listing the
        user's credential IDs would show anyone whether a username has passkeys, and the core's decoy
        logins for unknown usernames (interface §7) would look different from real ones.
        verify() still checks that the passkey used belongs to THIS user.
        """
        options = generate_authentication_options(
            rp_id=self.settings.rp_id,
            timeout=LOGIN_TIMEOUT_MS,
            allow_credentials=[],
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        # Keyed by login_id: the same user may have two logins open (two tabs) without clashing.
        self.challenges.save("auth", ctx.login_id, {
            "challenge": bytes_to_base64url(options.challenge),
            "user_id": user_id,
        }, ttl_s=LOGIN_TTL_S)
        return {"options": json.loads(options_to_json(options))}

    async def verify(self, user_id: str, payload: dict, ctx: LoginContext) -> FactorResult:
        """Check the signed challenge. Wrong signature / origin / device: rejected (error null)."""
        pending = self.challenges.take("auth", ctx.login_id)  # single use, whatever happens next
        if not isinstance(payload, dict):
            return self._result(False, error="bad_payload")
        if "client_error" in payload:
            name = payload.get("client_error")
            if name in CANCELLED_ERRORS:
                return self._result(False, error="cancelled")
            return self._result(False, error="unavailable" if name in UNAVAILABLE_ERRORS else "bad_payload")
        credential = payload.get("credential")
        if not isinstance(credential, dict):
            return self._result(False, error="bad_payload")

        stored_credentials = self.store.credentials(user_id)
        if not stored_credentials:
            return self._result(False, error="not_enrolled")
        if pending is None or pending.get("user_id") != user_id:
            return self._result(False, error="timeout")  # expired (2 min), never started, or already used

        try:
            raw_id = base64url_to_bytes(credential["rawId"])
        except (KeyError, TypeError, ValueError):
            return self._result(False, error="bad_payload")
        stored = next((c for c in stored_credentials if c.credential_id == raw_id), None)
        if stored is None:
            # A passkey of another account (or from another site): the factor ran, the user failed.
            return self._result(False)

        try:
            verified = verify_authentication_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(pending["challenge"]),
                expected_rp_id=self.settings.rp_id,
                expected_origin=list(self.settings.origins),
                credential_public_key=stored.public_key,
                credential_current_sign_count=stored.sign_count,
                require_user_verification=True,
            )
        except InvalidAuthenticationResponse as error:
            # Bad signature, other challenge or origin (phishing page), no user verification,
            # or a counter that went backwards (a cloned key).
            logger.info("passkey login rejected for %s: %s", user_id, error)
            return self._result(False)
        except (WebAuthnException, ValueError, KeyError, TypeError) as error:
            logger.info("malformed passkey login for %s: %s", user_id, error)
            return self._result(False, error="bad_payload")

        self.store.record_use(stored.credential_id, verified.new_sign_count)
        return self._result(True, user_verified=verified.user_verified, backed_up=verified.credential_backed_up)

    def _result(self, accepted: bool, error: str | None = None, user_verified: bool = False,
                backed_up: bool = False) -> FactorResult:
        # duration_ms = 0: the core measures the time from challenge to answer (interface §5).
        # Context only when the factor ran (error null); keys from interface §5.
        context = {} if error else {"user_verified": user_verified, "backed_up": backed_up}
        return FactorResult(factor=self.name, accepted=accepted, score=1.0 if accepted else 0.0,
                            duration_ms=0, context=context, error=error)

    # --- registration (week 5) ------------------------------------------------------------

    async def enroll_start(self, user_id: str, ctx: LoginContext) -> dict:
        """Registration options for @simplewebauthn/browser startRegistration() / credentials.create()."""
        existing = self.store.credentials(user_id)
        # All of a user's passkeys share one user handle; a new user gets a fresh random one.
        handle = existing[0].user_handle if existing else secrets.token_bytes(USER_HANDLE_BYTES)
        user_name = self.store.user_name(user_id)

        options = generate_registration_options(
            rp_id=self.settings.rp_id,
            rp_name=self.settings.rp_name,
            user_id=handle,
            user_name=user_name,
            user_display_name=user_name,
            timeout=REGISTRATION_TIMEOUT_MS,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,  # login uses an empty allowCredentials list
                user_verification=UserVerificationRequirement.REQUIRED,  # fingerprint / face / PIN, not just a tap
            ),
            # attestation stays at the default "none": we do not need the device model (privacy, DESIGN.md §3).
            # The same device must not be registered twice for this user.
            exclude_credentials=[PublicKeyCredentialDescriptor(id=c.credential_id) for c in existing],
        )
        self.challenges.save("reg", user_id, {
            "challenge": bytes_to_base64url(options.challenge),
            "user_handle": bytes_to_base64url(handle),
        }, ttl_s=REGISTRATION_TTL_S)
        return {"options": json.loads(options_to_json(options))}

    async def enroll_finish(self, user_id: str, payload: dict, ctx: LoginContext) -> EnrollResult:
        """Check the new credential and store its public key. Reasons: see the table in UPLOAD.md."""
        # Take the challenge first, whatever the payload: every attempt uses it up (single use).
        pending = self.challenges.take("reg", user_id)
        if not isinstance(payload, dict):
            return EnrollResult(done=False, reason="bad_payload")
        if "client_error" in payload:
            # The browser prompt failed: NotAllowedError = user closed it or it timed out (DESIGN.md §6).
            return EnrollResult(done=False, reason="cancelled")
        credential = payload.get("credential")
        if not isinstance(credential, dict):
            return EnrollResult(done=False, reason="bad_payload")
        if pending is None:
            return EnrollResult(done=False, reason="expired")  # no enroll_start, too slow, or already used

        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(pending["challenge"]),
                expected_rp_id=self.settings.rp_id,
                expected_origin=list(self.settings.origins),
                require_user_verification=True,
            )
        except InvalidRegistrationResponse as error:
            # Well-formed but wrong: other challenge, other origin/RP ID (phishing page), no user verification.
            logger.info("passkey registration rejected for %s: %s", user_id, error)
            return EnrollResult(done=False, reason="rejected")
        except (WebAuthnException, ValueError, KeyError, TypeError) as error:
            logger.info("malformed passkey registration for %s: %s", user_id, error)
            return EnrollResult(done=False, reason="bad_payload")

        if self.store.credential_exists(verified.credential_id):
            return EnrollResult(done=False, reason="already_registered")

        self.store.add(StoredCredential(
            credential_id=verified.credential_id,
            user_id=user_id,
            user_handle=base64url_to_bytes(pending["user_handle"]),
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            transports=_transports(credential),
            backed_up=verified.credential_backed_up,
        ))
        return EnrollResult(done=True, remaining=0)


def _transports(credential: dict) -> list[str]:
    """Store the browser's transport hints as credential metadata. Unknown values are dropped."""
    response = credential.get("response")
    values = response.get("transports") if isinstance(response, dict) else None
    if not isinstance(values, list):
        return []
    return [t for t in values if isinstance(t, str) and t in KNOWN_TRANSPORTS]

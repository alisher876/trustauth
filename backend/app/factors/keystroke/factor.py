"""Real keystroke-rhythm factor (week 8): enrollment of 10 typings + scaled Manhattan scoring.

Implements the Factor interface (docs/interface.md §4) as designed in keystroke/DESIGN.md.

How it fits the login (interface §6.3): keystroke has no screen of its own. The password screen sends
`{"password": ..., "keystroke": {"events": [...]}}`; the core checks the password and, only if it is
correct, calls verify() here with payload["keystroke"]. Whether a rejected keystroke blocks the login is
the core's decision (week 8: it does not, decisions.md D6); this class only measures and reports.

Enrollment (Account page, KeystrokeScreen.tsx): the user types their password 10 times. Each typing is
sent to enroll_finish() WITH the password, which is checked first: a sample is only stored if the typed
password is the user's real one (otherwise a typo, or someone else at the keyboard, ends up in the profile).
"""

from __future__ import annotations

import os
from typing import Awaitable, Callable

from app.factors.base import EnrollResult, FactorResult, LoginContext, get_factor
from app.factors.keystroke.features import FeatureError, extract_features, n_keys_from_features
from app.factors.keystroke.model import ENROLL_SAMPLES, THRESHOLD, ModelError, fit, score
from app.factors.keystroke.storage import KeystrokeStore, SqlKeystrokeStore

# (user_id, password, ctx) -> True if it is the user's correct password
PasswordCheck = Callable[[str, str, LoginContext], Awaitable[bool]]


def threshold() -> float:
    """KEYSTROKE_THRESHOLD environment variable (for tuning in weeks 12-15), default model.THRESHOLD."""
    value = float(os.getenv("KEYSTROKE_THRESHOLD", THRESHOLD))
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"KEYSTROKE_THRESHOLD must be in 0..1, got {value}")
    return value


async def _check_with_password_factor(user_id: str, password: str, ctx: LoginContext) -> bool:
    """Ask the registered password factor (through the registry, never its internals)."""
    result = await get_factor("password").verify(user_id, {"password": password}, ctx)
    return result.accepted


class KeystrokeFactor:
    name = "keystroke"

    def __init__(self, store: KeystrokeStore | None = None, password_check: PasswordCheck | None = None) -> None:
        self.store = store or SqlKeystrokeStore()
        self.password_check = password_check or _check_with_password_factor

    # --- state -------------------------------------------------------------------------------------

    async def is_enrolled(self, user_id: str) -> bool:
        return len(self.store.get_samples(user_id)) >= ENROLL_SAMPLES

    def is_available(self, ctx: LoginContext) -> bool:
        # v1: on-screen phone keyboards give unreliable timings (DESIGN.md §6).
        return ctx.device_type == "laptop"

    # --- login ---------------------------------------------------------------------------------------

    async def start(self, user_id: str, ctx: LoginContext) -> dict:
        samples = self.store.get_samples(user_id)
        return {"mode": "with_password", "expected_keys": n_keys_from_features(samples[0]) if samples else None}

    async def verify(self, user_id: str, payload: dict, ctx: LoginContext) -> FactorResult:
        events = payload.get("events") if isinstance(payload, dict) else None
        if not isinstance(events, list):
            return self._result(False, error="bad_payload")

        samples = self.store.get_samples(user_id)
        if len(samples) < ENROLL_SAMPLES:
            return self._capture_only(events)

        n_keys = n_keys_from_features(samples[0])
        try:
            features = extract_features(events, expected_keys=n_keys)
        except FeatureError as problem:
            return self._result(False, error="bad_payload", context={"problem": str(problem)})
        try:
            profile = fit(samples)
            value, d = score(profile, features)
        except ModelError:
            return self._result(False, error="internal")  # stored samples are damaged
        limit = threshold()
        return self._result(value >= limit, score=value, context={
            "n_keys": n_keys, "n_samples": profile.n_samples, "d": round(d, 3), "d_ref": round(profile.d_ref, 3),
            "threshold": limit})

    def _capture_only(self, events: list) -> FactorResult:
        """Not enrolled yet: still check the capture (week 7 behaviour), the Trust Lab skips these rows."""
        try:
            features = extract_features(events)
        except FeatureError as problem:
            return self._result(False, error="bad_payload", context={"capture_only": True, "problem": str(problem)})
        return self._result(False, error="not_enrolled", context={
            "capture_only": True, "n_keys": n_keys_from_features(features), "n_features": len(features)})

    # --- enrollment ----------------------------------------------------------------------------------

    async def enroll_start(self, user_id: str, ctx: LoginContext) -> dict:
        """Start (again) from zero: old samples belong to an old password or an old way of typing."""
        self.store.clear(user_id)
        return {"mode": "with_password", "samples_needed": ENROLL_SAMPLES}

    async def enroll_finish(self, user_id: str, payload: dict, ctx: LoginContext) -> EnrollResult:
        """One typing per call. remaining = how many more are needed; reason = why this one was refused."""
        have = len(self.store.get_samples(user_id))
        if have >= ENROLL_SAMPLES:
            return EnrollResult(done=True, remaining=0)  # a retry must not change a completed profile
        remaining = max(ENROLL_SAMPLES - have, 0)
        if not isinstance(payload, dict):
            return EnrollResult(done=False, remaining=remaining, reason="bad_payload")
        password = payload.get("password")
        events = (payload.get("keystroke") or {}).get("events") if isinstance(payload.get("keystroke"), dict) else None
        if not isinstance(password, str) or not password:
            return EnrollResult(done=False, remaining=remaining, reason="bad_payload")
        if not isinstance(events, list) or not events:
            return EnrollResult(done=False, remaining=remaining, reason="no_timings")  # pasted / autofilled
        if not await self.password_check(user_id, password, ctx):
            return EnrollResult(done=False, remaining=remaining, reason="wrong_password")
        try:
            features = extract_features(events)
        except FeatureError:
            return EnrollResult(done=False, remaining=remaining, reason="retype")  # Backspace, key not released
        samples = self.store.get_samples(user_id)
        if samples and len(features) != len(samples[0]):
            return EnrollResult(done=False, remaining=remaining, reason="different_length")
        have = self.store.add_sample(user_id, features)
        remaining = max(ENROLL_SAMPLES - have, 0)
        return EnrollResult(done=remaining == 0, remaining=remaining)

    # --- helpers -------------------------------------------------------------------------------------

    def _result(self, accepted: bool, score: float = 0.0, error: str | None = None,
                context: dict | None = None) -> FactorResult:
        # duration_ms = 0: the core copies the password's time (same screen, interface §6.3).
        return FactorResult(factor=self.name, accepted=accepted, score=round(score, 4), duration_ms=0,
                            context=context or {}, error=error)

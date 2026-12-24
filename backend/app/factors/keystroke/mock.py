"""Mock keystroke factor (week 3). Stands in for the real typing-rhythm factor until weeks 8-11.

Same name, availability rule, start() shape and context keys as the real factor
(keystroke/DESIGN.md §7). Keystroke is only selected together with password
(interface §6.3); the core takes care of that, not this class.
"""

from app.factors.base import FactorResult, LoginContext, MockFactor
from app.factors.keystroke.features import FeatureError, extract_features, n_keys_from_features

CMU_PASSWORD_KEYS = 11  # ".tie5Roanl" + Enter; the real value comes from the user's enrollment


class MockKeystroke(MockFactor):
    name = "keystroke"
    binary = False  # biometric: score 0.9 accepted / 0.1 rejected
    mock_context = {"n_keys": CMU_PASSWORD_KEYS}

    def is_available(self, ctx: LoginContext) -> bool:
        # v1: on-screen phone keyboards give unreliable timings (keystroke/DESIGN.md §6).
        return self.available and ctx.device_type == "laptop"

    async def start(self, user_id: str, ctx: LoginContext) -> dict:
        return {"mode": "with_password", "expected_keys": CMU_PASSWORD_KEYS, "mock": True}

    async def verify(self, user_id: str, payload: dict, ctx: LoginContext) -> FactorResult:
        """Mock payloads ({"mock_accept": ...}) as before. Week 7: REAL browser events ({"events": [...]})
        are turned into timing features to check the capture end to end, but there is no user profile yet
        (enrollment + model: weeks 8-11), so the result is "capture only": not accepted, error not_enrolled,
        and context.capture_only = true so the Trust Lab skips the row (interface §10 #33).
        """
        if isinstance(payload, dict) and "events" in payload:
            try:
                features = extract_features(payload["events"])
            except FeatureError as problem:
                return FactorResult(factor=self.name, accepted=False, score=0.0, duration_ms=0, error="bad_payload",
                                    context={"capture_only": True, "problem": str(problem)})
            return FactorResult(factor=self.name, accepted=False, score=0.0, duration_ms=0, error="not_enrolled",
                                context={"capture_only": True, "n_keys": n_keys_from_features(features),
                                         "n_features": len(features)})
        return await super().verify(user_id, payload, ctx)

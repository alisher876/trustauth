"""Week 7: MockKeystroke receives REAL browser key timings (interface §6.3, §10 #33).

No user profile exists yet (enrollment + model: weeks 8-11), so the result is capture-only: never accepted,
error not_enrolled, and context.capture_only = true so the Trust Lab skips the row.
"""

import asyncio

from app.factors.base import LoginContext
from app.factors.keystroke.mock import MockKeystroke

LAPTOP = LoginContext(login_id="l1", device_type="laptop")


def typed(n_keys: int) -> list[dict]:
    """n keys, opaque labels k1..kn, 150 ms apart, each held 90 ms (what screens/keystroke.ts sends)."""
    events = []
    for i in range(n_keys):
        events += [{"key": f"k{i + 1}", "type": "down", "t": i * 150.0},
                   {"key": f"k{i + 1}", "type": "up", "t": i * 150.0 + 90}]
    return events


def verify(payload):
    return asyncio.run(MockKeystroke().verify("u1", payload, LAPTOP))


def test_real_events_become_features_but_are_not_judged():
    result = verify({"events": typed(10)})
    assert (result.accepted, result.score, result.error) == (False, 0.0, "not_enrolled")
    assert result.context == {"capture_only": True, "n_keys": 10, "n_features": 28}  # 3n - 2


def test_shift_is_skipped_like_cmu():
    events = [{"key": "Shift", "type": "down", "t": 0}] + typed(3) + [{"key": "Shift", "type": "up", "t": 500}]
    assert verify({"events": events}).context["n_keys"] == 3


def test_a_corrected_typo_is_a_bad_sample():
    events = typed(4) + [{"key": "Backspace", "type": "down", "t": 700}, {"key": "Backspace", "type": "up", "t": 760}]
    result = verify({"events": events})
    assert result.error == "bad_payload" and result.context["capture_only"] is True


def test_a_key_never_released_is_a_bad_sample():
    result = verify({"events": typed(3) + [{"key": "k4", "type": "down", "t": 600}]})
    assert result.error == "bad_payload"


def test_mock_payloads_still_work():
    assert verify({"mock_accept": True}).accepted is True

"""Real keystroke factor (week 8): enrollment with the password, then scoring at login."""

import asyncio
import random

import pytest

from app.factors.base import Factor, LoginContext
from app.factors.keystroke.factor import KeystrokeFactor
from app.factors.keystroke.storage import InMemoryKeystrokeStore

LAPTOP = LoginContext(login_id="l1", device_type="laptop")
PHONE = LoginContext(login_id="l2", device_type="phone")
PASSWORD = "correct horse"


def typed(holds: list[float], gaps: list[float]) -> list[dict]:
    """Browser events for one typing: key i held holds[i] ms, next key pressed gaps[i] ms after this one."""
    events, t = [], 0.0
    for i, hold in enumerate(holds):
        events += [{"key": f"k{i + 1}", "type": "down", "t": t}, {"key": f"k{i + 1}", "type": "up", "t": t + hold}]
        if i < len(gaps):
            t += gaps[i]
    return events


def person(rng: random.Random, hold: float, gap: float, n_keys: int = 8, jitter: float = 8.0) -> list[dict]:
    """One typing of somebody with a typical hold and gap time (ms), with a little natural variation."""
    return typed([hold + rng.gauss(0, jitter) for _ in range(n_keys)],
                 [gap + rng.gauss(0, jitter) for _ in range(n_keys - 1)])


async def correct_password_only(user_id: str, password: str, ctx: LoginContext) -> bool:
    return password == PASSWORD


def make_factor():
    return KeystrokeFactor(store=InMemoryKeystrokeStore(), password_check=correct_password_only)


def run(coro):
    return asyncio.run(coro)


def enroll(factor, rng, hold=90.0, gap=160.0):
    run(factor.enroll_start("u1", LAPTOP))
    results = [run(factor.enroll_finish("u1", {"password": PASSWORD, "keystroke": {"events": person(rng, hold, gap)}},
                                        LAPTOP)) for _ in range(10)]
    return results


def test_implements_the_factor_interface():
    assert isinstance(make_factor(), Factor)


def test_enrollment_takes_ten_typings():
    factor, rng = make_factor(), random.Random(1)
    assert run(factor.enroll_start("u1", LAPTOP)) == {"mode": "with_password", "samples_needed": 10}
    results = enroll(factor, rng)
    assert [r.remaining for r in results] == [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]
    assert [r.done for r in results] == [False] * 9 + [True]
    assert run(factor.is_enrolled("u1"))
    assert run(factor.start("u1", LAPTOP)) == {"mode": "with_password", "expected_keys": 8}


def test_retrying_final_enrollment_does_not_change_completed_profile():
    factor, rng = make_factor(), random.Random(6)
    run(factor.enroll_start("u1", LAPTOP))
    for _ in range(10):
        payload = {"password": PASSWORD, "keystroke": {"events": person(rng, 90, 160)}}
        result = run(factor.enroll_finish("u1", payload, LAPTOP))
    assert (result.done, result.remaining) == (True, 0)
    samples = factor.store.get_samples("u1")
    assert len(samples) == 10

    retry = run(factor.enroll_finish("u1", payload, LAPTOP))

    assert (retry.done, retry.remaining, retry.reason) == (True, 0, None)
    assert factor.store.get_samples("u1") == samples


@pytest.mark.parametrize("payload, reason", [
    ({"password": "wrong", "keystroke": {"events": typed([90] * 8, [160] * 7)}}, "wrong_password"),
    ({"password": PASSWORD}, "no_timings"),  # pasted: no events
    ({"password": PASSWORD, "keystroke": {"events": typed([90] * 8, [160] * 7)
                                          + [{"key": "Backspace", "type": "down", "t": 2000},
                                             {"key": "Backspace", "type": "up", "t": 2050}]}}, "retype"),
    ({"keystroke": {"events": typed([90] * 8, [160] * 7)}}, "bad_payload"),
])
def test_refused_typings_are_not_stored(payload, reason):
    factor = make_factor()
    run(factor.enroll_start("u1", LAPTOP))
    result = run(factor.enroll_finish("u1", payload, LAPTOP))
    assert (result.done, result.remaining, result.reason) == (False, 10, reason)
    assert factor.store.get_samples("u1") == []


def test_a_typing_with_another_number_of_keys_is_refused():
    factor = make_factor()
    run(factor.enroll_start("u1", LAPTOP))
    run(factor.enroll_finish("u1", {"password": PASSWORD, "keystroke": {"events": typed([90] * 8, [160] * 7)}}, LAPTOP))
    result = run(factor.enroll_finish("u1", {"password": PASSWORD, "keystroke": {"events": typed([90] * 9, [160] * 8)}},
                                      LAPTOP))
    assert (result.remaining, result.reason) == (9, "different_length")


def test_enroll_start_again_forgets_old_samples():
    factor = make_factor()
    enroll(factor, random.Random(2))
    run(factor.enroll_start("u1", LAPTOP))
    assert not run(factor.is_enrolled("u1"))


def test_genuine_user_accepted_imposter_rejected():
    factor, rng = make_factor(), random.Random(3)
    enroll(factor, rng, hold=90, gap=160)
    genuine = run(factor.verify("u1", {"events": person(rng, 90, 160)}, LAPTOP))
    imposter = run(factor.verify("u1", {"events": person(rng, 140, 260)}, LAPTOP))  # slower, longer holds
    assert genuine.accepted and genuine.error is None and genuine.score >= 0.29
    assert not imposter.accepted and imposter.error is None and imposter.score < 0.29
    assert genuine.context["n_keys"] == 8 and genuine.context["n_samples"] == 10
    assert genuine.context["threshold"] == 0.29
    assert "capture_only" not in genuine.context  # real research data now


def test_threshold_from_environment(monkeypatch):
    factor, rng = make_factor(), random.Random(4)
    enroll(factor, rng)
    monkeypatch.setenv("KEYSTROKE_THRESHOLD", "0.0")
    assert run(factor.verify("u1", {"events": person(rng, 300, 600)}, LAPTOP)).accepted


def test_login_typing_with_wrong_length_is_bad_payload():
    factor = make_factor()
    enroll(factor, random.Random(5))
    result = run(factor.verify("u1", {"events": typed([90] * 5, [160] * 4)}, LAPTOP))
    assert (result.accepted, result.error) == (False, "bad_payload")
    assert "expected 8 keystrokes" in result.context["problem"]


def test_not_enrolled_is_capture_only_like_week_7():
    result = run(make_factor().verify("u1", {"events": typed([90] * 10, [150] * 9)}, LAPTOP))
    assert (result.accepted, result.error) == (False, "not_enrolled")
    assert result.context == {"capture_only": True, "n_keys": 10, "n_features": 28}


def test_only_on_laptops():
    factor = make_factor()
    assert factor.is_available(LAPTOP) and not factor.is_available(PHONE)


def test_no_events_is_bad_payload():
    assert run(make_factor().verify("u1", {}, LAPTOP)).error == "bad_payload"

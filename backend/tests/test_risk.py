"""Risk score v1 (app/engine/risk.py) and how it sets the number of factors (week 5).

The first part tests the pure rules; the second part runs logins through the API
(same setup as test_week4_core.py: SQLite + fakeredis + mock factors).
"""

from datetime import datetime

import pytest

from app.core import context
from app.engine.risk import RISK_LEVELS, assess_risk, level_for
from app.engine.selection import FACTORS_FOR_RISK, k_for_risk, select_fixed
from app.factors.base import LoginContext
from tests.test_week4_core import client, db_session, login, rows, store  # noqa: F401 (pytest fixtures)


def ctx(**fields) -> LoginContext:
    """A daytime login from a known device and network (0 points), changed by `fields`."""
    values = {"login_id": "l1", "device_type": "laptop", "known_device": True, "network": "known", "hour": 12}
    return LoginContext(**{**values, **fields})


# --- the rules ------------------------------------------------------------------------------


@pytest.mark.parametrize(("fields", "points", "level"), [
    ({}, 0, "low"),
    ({"network": "unknown"}, 1, "low"),  # travelling with your own laptop
    ({"hour": 3}, 1, "low"),
    ({"known_device": False}, 2, "medium"),
    ({"known_device": False, "network": "unknown"}, 3, "medium"),
    ({"known_device": False, "network": "unknown", "hour": 3}, 4, "high"),
    ({"recent_failures": 1}, 1, "low"),
    ({"recent_failures": 3}, 2, "medium"),
    ({"recent_failures": 3, "network": "unknown", "hour": 2}, 4, "high"),
    ({"known_device": False, "network": "unknown", "hour": 0, "recent_failures": 5}, 6, "high"),
])
def test_points_and_levels(fields, points, level):
    risk = assess_risk(ctx(**fields))
    assert (risk.points, risk.level) == (points, level)


def test_reasons_name_every_sign():
    risk = assess_risk(ctx(known_device=False, network="unknown", hour=5, recent_failures=2))
    assert risk.reasons == ("new_device", "unknown_network", "night", "some_failures")
    assert assess_risk(ctx()).reasons == ()
    assert assess_risk(ctx(recent_failures=4)).reasons == ("many_failures",)  # replaces some_failures


@pytest.mark.parametrize(("hour", "night"), [(23, False), (0, True), (5, True), (6, False)])
def test_night_window_edges(hour, night):
    assert ("night" in assess_risk(ctx(hour=hour)).reasons) is night


def test_more_signs_never_lower_the_level():
    # Adding a warning sign must never make a login look safer.
    order = {level: i for i, level in enumerate(RISK_LEVELS)}
    base = ctx()
    for change in ({"known_device": False}, {"network": "unknown"}, {"hour": 1}, {"recent_failures": 3}):
        assert order[assess_risk(ctx(**change)).level] >= order[assess_risk(base).level]


def test_level_boundaries():
    assert [level_for(p) for p in range(6)] == ["low", "low", "medium", "medium", "high", "high"]
    with pytest.raises(ValueError):
        level_for(-1)


def test_to_dict_is_json_ready():
    assert assess_risk(ctx(hour=2)).to_dict() == {"level": "low", "points": 1, "reasons": ["night"]}


# --- number of factors ----------------------------------------------------------------------


def test_k_grows_with_risk():
    assert [k_for_risk(level) for level in RISK_LEVELS] == [1, 2, 3]
    assert FACTORS_FOR_RISK["low"] <= FACTORS_FOR_RISK["medium"] <= FACTORS_FOR_RISK["high"]
    with pytest.raises(ValueError):
        k_for_risk("extreme")


def test_plan_is_cut_to_the_usable_factors():
    # High risk asks for 3, but a user with 2 usable factors gets 2 (the caller decides what to do).
    assert select_fixed(["passkey", "password"], k=k_for_risk("high")) == ["password", "passkey"]


# --- through the API --------------------------------------------------------------------------


def test_first_login_is_medium_second_is_low(client, db_session):
    client.post("/auth/register", json={"username": "alice"})
    first = client.post("/auth/login/start", json={"username": "alice"}).json()
    assert first["factors"] == ["password", "passkey"]  # new device + unknown network = 3 points

    login(client)  # finishes a login, so this browser and IP become known
    second = client.post("/auth/login/start", json={"username": "alice"}).json()
    assert second["factors"] == ["password"]  # known device and network = low = 1 factor
    assert "risk" not in second  # the level is logged, never shown to the browser (interface §7)


def test_risk_is_logged_with_its_reasons(client, db_session):
    client.post("/auth/register", json={"username": "alice"})
    login(client)
    row = rows(db_session)[0]
    assert row.risk_level == "medium"
    assert row.context["risk"] == {"points": 3, "reasons": ["new_device", "unknown_network"]}


def test_night_login_is_high_risk(client, db_session, monkeypatch):
    monkeypatch.setattr(context, "now_tashkent", lambda: datetime(2026, 11, 26, 3, 0, tzinfo=context.TASHKENT))
    client.post("/auth/register", json={"username": "alice"})
    login(client)
    row = rows(db_session)[0]
    assert row.risk_level == "high" and "night" in row.context["risk"]["reasons"]
    assert row.selected_factors == ["password", "passkey"]  # wants 3, only 2 are usable


def test_unknown_username_gets_the_same_number_of_factors(client):
    client.post("/auth/register", json={"username": "alice"})
    real = client.post("/auth/login/start", json={"username": "alice"}).json()
    fake = client.post("/auth/login/start", json={"username": "nobody"}).json()
    assert len(fake["factors"]) == len(real["factors"])

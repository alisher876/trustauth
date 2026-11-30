"""Selection engine v1 (week 6): trust table, the adaptive score, the four selectors, and the API wiring.

Random choices use a seeded random.Random, so every test gives the same result on every run.
Statistical tests draw thousands of plans and check frequencies with wide margins.
"""

import json
import math
import random
import time
from collections import Counter

import pytest

from app.core import auth_routes
from app.core.history import recent_plans
from app.engine.selection import (
    DIM_FACE_FIT,
    MIN_SCORE,
    REPETITION_WEIGHT,
    context_fit,
    factor_scores,
    repetition_penalty,
    select,
    weighted_pick,
)
from app.engine.trust_table import UNKNOWN_TRUST, TrustTable, load_trust_table
from app.factors.base import LoginContext
from tests.test_week4_core import client, db_session, login, rows, store  # noqa: F401 (pytest fixtures)

ALL = ["password", "passkey", "face", "phone_approval"]
TABLE = TrustTable("test", {
    "password": {"laptop_normal": 0.60, "laptop_dim": 0.60},
    "passkey": {"laptop_normal": 0.90, "laptop_dim": 0.90},
    "face": {"laptop_normal": 0.80, "laptop_dim": 0.50},
    "phone_approval": {"laptop_normal": 0.70},
})


def ctx(**fields) -> LoginContext:
    values = {"login_id": "l1", "device_type": "laptop", "has_camera": True, "webauthn_supported": True}
    return LoginContext(**{**values, **fields})


def entropy(plans) -> float:
    counts = Counter(tuple(sorted(p)) for p in plans)
    total = sum(counts.values())
    return -sum(c / total * math.log2(c / total) for c in counts.values())


# --- trust table ------------------------------------------------------------------------------------


def test_trust_table_gaps():
    assert TABLE.trust("face", "laptop_dim") == 0.50
    assert TABLE.trust("phone_approval", "phone_dim") == 0.70  # missing condition: average of the others
    assert TABLE.trust("password", "phone_normal") == pytest.approx(0.60)
    assert TABLE.trust("keystroke", "laptop_normal") == UNKNOWN_TRUST  # missing factor


def test_trust_table_file(tmp_path):
    path = tmp_path / "trust_table.json"
    path.write_text(json.dumps({"version": "v9", "factors": {"face": {"laptop_normal": {"trust": 0.8, "ci": [0.7, 0.9], "n": 50}}}}))
    table = load_trust_table(path)
    assert (table.version, table.trust("face", "laptop_normal")) == ("v9", 0.8)


def test_missing_or_broken_file_does_not_stop_logins(tmp_path):
    assert load_trust_table(tmp_path / "nope.json").trust("face", "laptop_normal") == UNKNOWN_TRUST
    broken = tmp_path / "broken.json"
    broken.write_text('{"factors": {"face": {"laptop_normal": {"trust": 7}}}}')  # out of 0..1
    assert load_trust_table(broken).values == {}


def test_the_teams_real_table_loads():
    table = load_trust_table()  # trust-lab/output/trust_table.json in the repository
    assert table.values, "trust-lab/output/trust_table.json is missing or empty"
    assert all(0 <= v <= 1 for conditions in table.values.values() for v in conditions.values())


# --- the score ------------------------------------------------------------------------------------------


def test_context_fit():
    assert context_fit("face", ctx()) == 1.0
    assert context_fit("face", ctx(light_hint="dim")) == DIM_FACE_FIT
    assert context_fit("face", ctx(light_hint="dim", light="normal")) == 1.0  # measured light wins
    assert context_fit("face", ctx(has_camera=False)) == 0.0
    assert context_fit("passkey", ctx(webauthn_supported=False)) == 0.0
    assert context_fit("password", ctx(has_camera=False, webauthn_supported=False)) == 1.0


def test_repetition_penalty():
    recent = [["password", "passkey"], ["password", "face"], ["password"], ["passkey"]]
    assert repetition_penalty("password", recent) == pytest.approx(REPETITION_WEIGHT * 3 / 4)
    assert repetition_penalty("phone_approval", recent) == 0.0
    assert repetition_penalty("password", []) == 0.0


def test_factor_scores():
    scores = factor_scores(ALL + ["keystroke"], ctx(), TABLE)
    assert scores == {"password": 0.60, "passkey": 0.90, "face": 0.80, "phone_approval": 0.70}  # keystroke: never alone
    dim = factor_scores(ALL, ctx(light_hint="dim", has_camera=True), TABLE)
    assert dim["face"] == pytest.approx(0.50 * DIM_FACE_FIT)  # trust in dim light x dim fit
    assert "face" not in factor_scores(ALL, ctx(has_camera=False), TABLE)
    low = TrustTable("t", {"password": {"laptop_normal": 0.05}})
    assert factor_scores(["password"], ctx(), low, [["password"]] * 5)["password"] == MIN_SCORE


# --- the selectors --------------------------------------------------------------------------------------


def draw(selector, n=3000, k=2, usable=ALL, context=None, recent=None, seed=1):
    rng = random.Random(seed)
    return [select(selector, usable, context or ctx(), k, TABLE, recent, rng).plan for _ in range(n)]


def test_every_plan_is_valid():
    for selector in ("adaptive", "random", "greedy", "fixed"):
        for k in (1, 2, 3, 6):
            for plan in draw(selector, n=200, k=k):
                assert len(plan) == min(k, len(ALL)) and len(set(plan)) == len(plan) and set(plan) <= set(ALL)


def test_spare_holds_the_rest_best_first():
    selection = select("adaptive", ALL, ctx(), 1, TABLE, rng=random.Random(3))
    assert sorted(selection.plan + selection.spare) == sorted(ALL)
    scores = [selection.scores[f] for f in selection.spare]
    assert scores == sorted(scores, reverse=True)


def test_fixed_and_greedy_never_change():
    assert {tuple(p) for p in draw("fixed", n=50)} == {("password", "passkey")}
    assert {tuple(p) for p in draw("greedy", n=50)} == {("passkey", "face")}  # the two highest trust x fit


def test_adaptive_prefers_trusted_factors():
    counts = Counter(f for plan in draw("adaptive", k=1) for f in plan)
    assert counts["passkey"] > counts["face"] > counts["phone_approval"] > counts["password"] > 0


def test_adaptive_is_less_predictable_than_fixed_and_greedy():
    adaptive, randomly = entropy(draw("adaptive")), entropy(draw("random"))
    assert entropy(draw("fixed")) == 0.0 and entropy(draw("greedy")) == 0.0
    assert adaptive > 1.5  # 6 possible pairs; log2(6) = 2.58 is the maximum
    assert adaptive < randomly  # trust-aware, so less spread than pure chance


def test_category_diversity():
    # passkey and phone_approval are both "have": as a pair they should be rare.
    usable = ["passkey", "phone_approval", "face"]
    pairs = Counter(tuple(sorted(p)) for p in draw("adaptive", usable=usable))
    assert pairs[("passkey", "phone_approval")] < 0.12 * sum(pairs.values())
    without = Counter()
    rng = random.Random(1)
    scores = factor_scores(usable, ctx(), TABLE)
    for _ in range(3000):
        without[tuple(sorted(weighted_pick(scores, 2, rng, diversity=1.0)))] += 1
    assert without[("passkey", "phone_approval")] > 2 * pairs[("passkey", "phone_approval")]


def test_repetition_penalty_spreads_choices():
    fresh = Counter(f for p in draw("adaptive", k=1) for f in p)
    tired = Counter(f for p in draw("adaptive", k=1, recent=[["passkey"]] * 5) for f in p)
    assert tired["passkey"] < fresh["passkey"]


def test_dim_light_makes_face_rarer():
    normal = Counter(f for p in draw("adaptive", k=1) for f in p)
    dim = Counter(f for p in draw("adaptive", k=1, context=ctx(light_hint="dim")) for f in p)
    assert dim["face"] < normal["face"] / 3


def test_selection_is_fast():
    started = time.perf_counter()
    draw("adaptive", n=1000, k=3)
    assert (time.perf_counter() - started) / 1000 < 0.005  # far under the 200 ms target


def test_bad_arguments():
    with pytest.raises(ValueError):
        select("smart", ALL, ctx(), 2, TABLE)
    with pytest.raises(ValueError):
        select("adaptive", ALL, ctx(), 0, TABLE)


# --- through the API ---------------------------------------------------------------------------------------


def test_adaptive_login_is_logged(client, db_session, monkeypatch):
    monkeypatch.setenv("SELECTOR", "adaptive")
    monkeypatch.setattr(auth_routes, "trust_table", lambda: TABLE)
    client.post("/auth/register", json={"username": "alice"})
    login(client)
    row = rows(db_session)[0]
    assert row.selector == "adaptive"
    selection = row.context["selection"]
    assert selection["trust_table"] == "test"
    # The passkey mock says "available", but this browser did not report WebAuthn: the engine's
    # context fit is 0, so passkey is left out and only password is scored.
    assert selection["scores"] == {"password": 0.6}
    assert row.selected_factors == ["password"]
    assert 0 <= selection["ms"] < 200


def test_recent_plans_newest_first(client, db_session):
    client.post("/auth/register", json={"username": "alice"})
    login(client)  # new device: password + passkey
    login(client)  # known now: password only
    user_id = rows(db_session)[0].user_id
    with db_session() as db:
        assert recent_plans(db, user_id, "laptop_normal") == [["password"], ["password", "passkey"]]
        assert recent_plans(db, user_id, "phone_dim") == []


def test_unknown_selector_setting_is_refused(monkeypatch):
    monkeypatch.setenv("SELECTOR", "clever")
    with pytest.raises(ValueError):
        auth_routes.selector_name()


# --- score details (admin page) ---------------------------------------------------------------------


def test_score_details_explain_the_score():
    from app.engine.selection import score_details
    details = score_details(ALL, ctx(light_hint="dim"), TABLE, [["passkey"], ["password"]])
    face = details["face"]
    assert (face["trust"], face["condition"], face["fit"]) == (0.50, "laptop_dim", DIM_FACE_FIT)
    assert face["fit_reason"] == "dim light (browser hint)"
    assert face["score"] == pytest.approx(0.50 * DIM_FACE_FIT)
    assert details["passkey"]["penalty"] == pytest.approx(REPETITION_WEIGHT / 2)
    assert (details["passkey"]["used_recently"], details["passkey"]["recent_logins"]) == (1, 2)
    assert details["password"]["fit_reason"] == "not affected by the environment"
    # the details give the same scores the selector uses
    assert {f: d["score"] for f, d in details.items()} == factor_scores(ALL, ctx(light_hint="dim"), TABLE,
                                                                        [["passkey"], ["password"]])


def test_no_camera_is_explained():
    from app.engine.selection import score_details
    face = score_details(ALL, ctx(has_camera=False), TABLE)["face"]
    assert (face["fit"], face["score"], face["fit_reason"]) == (0.0, 0.0, "no camera")


def test_every_selector_reports_details():
    for selector in ("adaptive", "fixed", "random", "greedy"):
        assert set(select(selector, ALL, ctx(), 2, TABLE, rng=random.Random(1)).details) == set(ALL)

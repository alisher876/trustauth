"""Face verification (week 6): the rules (verification.py), FaceFactor.verify and a login through the API.

The model is replaced by FakeEmbedder from test_enrollment.py: frames are tokens like "alice", "bob",
"alice:dim" or "no_face", turned into synthetic embeddings. The real model is exercised by
experiments/lfw_scores.py and test_pipeline.py (marked `model`).
"""

import asyncio
from types import SimpleNamespace

import fakeredis
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import create_tables, get_db
from app.core.login_store import LoginStore, get_store
from app.core.models import Attempt
from app.factors.base import LoginContext, MockFactor, clear_registry, register
from app.factors.face.factor import FaceFactor
from app.factors.face.pipeline import FrameError
from app.factors.face.storage import InMemoryFaceStore, SqlFaceStore
from app.factors.face.verification import FACE_THRESHOLD, choose_template, decide, pick_frames
from app.main import app
from tests.factors.face.test_enrollment import PEOPLE, USER, FakeEmbedder, embedding, frame

LAPTOP = LoginContext(login_id="l1", device_type="laptop", has_camera=True)
PHONE = LoginContext(login_id="l2", device_type="phone", has_camera=True)


def run(coro):
    return asyncio.run(coro)


# --- the rules ---------------------------------------------------------------------------------------


def test_pick_frames_spreads_out():
    assert pick_frames(15) == [0, 7, 14]
    assert pick_frames(15, 5) == [0, 4, 7, 10, 14]
    assert pick_frames(2) == [0, 1] and pick_frames(15, 1) == [7] and pick_frames(0) == []


def test_choose_template():
    laptop, phone = np.ones(512), np.zeros(512)
    assert choose_template({"laptop": laptop, "phone": phone}, "phone")[0] == "phone"
    assert choose_template({"laptop": laptop}, "phone")[0] == "laptop"  # the other one if needed
    assert choose_template({}, "laptop") is None


def test_same_person_is_accepted():
    outcome = decide([frame("alice")] * 3, PEOPLE["alice"])
    assert outcome.accepted and outcome.score > 0.9 and outcome.light == "normal" and outcome.n_used == 3


def test_other_person_is_rejected():
    outcome = decide([frame("bob")] * 3, PEOPLE["alice"])
    assert not outcome.accepted and 0.0 <= outcome.score < FACE_THRESHOLD


def test_median_ignores_one_bad_frame():
    # One frame of someone else (or a badly matched frame) does not decide the login.
    assert decide([frame("alice"), frame("alice"), frame("bob")], PEOPLE["alice"]).accepted


def test_no_usable_face():
    outcome = decide([frame("no_face"), frame("blurry")], PEOPLE["alice"])
    assert (outcome.accepted, outcome.score, outcome.reason, outcome.light) == (False, 0.0, "no_face", None)


def test_dim_light_is_reported():
    assert decide([frame("alice:dim")] * 3, PEOPLE["alice"]).light == "dim"


def test_negative_similarity_is_clipped_to_zero():
    assert decide([frame("alice")] * 3, -PEOPLE["alice"]).score == 0.0  # interface §5: score in 0..1


def test_threshold_is_a_parameter():
    assert not decide([frame("alice")] * 3, PEOPLE["alice"], threshold=0.999).accepted


# --- the factor -----------------------------------------------------------------------------------------


@pytest.fixture
def enrolled():
    store = InMemoryFaceStore()
    store.save(USER, "laptop", embedding("alice"), 8)
    return store


def test_available_with_a_camera(enrolled):
    factor = FaceFactor(enrolled, FakeEmbedder())
    assert factor.is_available(LAPTOP) is True
    assert factor.is_available(LoginContext(login_id="x", device_type="laptop", has_camera=False)) is False


def test_start_settings(enrolled):
    assert run(FaceFactor(enrolled, FakeEmbedder()).start(USER, LAPTOP)) == {
        "frames_needed": 18, "fps": 6, "blink_required": True, "timeout_s": 10}


def test_verify_accepts_the_enrolled_person(enrolled):
    result = run(FaceFactor(enrolled, FakeEmbedder()).verify(USER, {"frames": ["alice"] * 15, "fps": 5}, LAPTOP))
    assert (result.factor, result.accepted, result.error) == ("face", True, None)
    assert result.score > 0.8 and result.duration_ms == 0
    assert result.context == {"light": "normal", "template": "laptop", "liveness_passed": True, "blinks": 1,
                              "ear_open": 0.3, "ear_min": 0.12}


def test_matching_face_without_a_blink_is_rejected(enrolled):
    # A printed photo: the face matches, but no blink -> rejected; the score still shows the match.
    frames = ["alice"] * 17 + ["photo"]
    result = run(FaceFactor(enrolled, FakeEmbedder()).verify(USER, {"frames": frames}, LAPTOP))
    assert (result.accepted, result.error, result.context["liveness_passed"]) == (False, None, False)
    assert result.score > 0.8


def test_blink_is_not_required_when_switched_off(enrolled, monkeypatch):
    monkeypatch.setenv("FACE_REQUIRE_BLINK", "false")
    factor = FaceFactor(enrolled, FakeEmbedder())
    result = run(factor.verify(USER, {"frames": ["alice"] * 17 + ["photo"]}, LAPTOP))
    assert result.accepted and "liveness_passed" not in result.context
    assert factor.liveness.calls == 0
    assert run(factor.start(USER, LAPTOP))["blink_required"] is False


def test_missing_blink_model_makes_face_unavailable(enrolled):
    from app.factors.face.liveness import LivenessUnavailable

    class Missing:
        def check_frames(self, frames):
            raise LivenessUnavailable("mediapipe is not installed")

    result = run(FaceFactor(enrolled, FakeEmbedder(), Missing()).verify(USER, {"frames": ["alice"] * 18}, LAPTOP))
    assert (result.accepted, result.error, result.context) == (False, "unavailable", {"reason": "model_unavailable"})


def test_verify_rejects_someone_else(enrolled):
    result = run(FaceFactor(enrolled, FakeEmbedder()).verify(USER, {"frames": ["bob"] * 15}, LAPTOP))
    assert (result.accepted, result.error) == (False, None)  # the factor ran, the person failed
    assert result.context["light"] == "normal"


class CountingEmbedder(FakeEmbedder):
    def analyse_frames(self, frames):
        self.seen = list(frames)
        return super().analyse_frames(frames)


def test_only_three_frames_go_through_the_model(enrolled):
    embedder = CountingEmbedder()
    frames = ["no_face"] * 15
    for i in (0, 7, 14):
        frames[i] = "alice"
    result = run(FaceFactor(enrolled, embedder).verify(USER, {"frames": frames}, LAPTOP))
    assert embedder.seen == ["alice", "alice", "alice"] and result.accepted


def test_phone_login_uses_the_phone_template(enrolled):
    enrolled.save(USER, "phone", embedding("alice"), 6)
    result = run(FaceFactor(enrolled, FakeEmbedder()).verify(USER, {"frames": ["alice"] * 15}, PHONE))
    assert result.context["template"] == "phone"


def test_no_face_is_unavailable(enrolled):
    result = run(FaceFactor(enrolled, FakeEmbedder()).verify(USER, {"frames": ["no_face"] * 15}, LAPTOP))
    assert (result.accepted, result.error, result.context) == (False, "unavailable", {"reason": "no_face"})


def test_camera_refused_is_unavailable(enrolled):
    result = run(FaceFactor(enrolled, FakeEmbedder()).verify(USER, {"client_error": "NotAllowedError"}, LAPTOP))
    assert (result.error, result.context) == ("unavailable", {"reason": "camera"})


def test_not_enrolled():
    result = run(FaceFactor(InMemoryFaceStore(), FakeEmbedder()).verify(USER, {"frames": ["alice"] * 15}, LAPTOP))
    assert result.error == "not_enrolled"


@pytest.mark.parametrize("payload", [{}, {"frames": []}, {"frames": ["alice"] * 21}, {"frames": [1, 2]}, ["alice"]])
def test_bad_payloads(enrolled, payload):
    embedder = FakeEmbedder()
    assert run(FaceFactor(enrolled, embedder).verify(USER, payload, LAPTOP)).error == "bad_payload"
    assert embedder.calls == 0


def test_undecodable_frame(enrolled):
    factor = FaceFactor(enrolled, FakeEmbedder(error=FrameError("not base64")))
    assert run(factor.verify(USER, {"frames": ["x"] * 15}, LAPTOP)).error == "bad_payload"


def test_missing_model(enrolled):
    factor = FaceFactor(enrolled, FakeEmbedder(error=ImportError("insightface")))
    result = run(factor.verify(USER, {"frames": ["alice"] * 15}, LAPTOP))
    assert (result.error, result.context) == ("unavailable", {"reason": "model_unavailable"})


def test_warm_up_runs_the_model_once():
    calls = []
    model = SimpleNamespace(get=lambda image: calls.append(image.shape) or [])
    embedder = SimpleNamespace(_model=lambda: model)
    FaceFactor(InMemoryFaceStore(), embedder).warm_up()
    assert calls == [(480, 640, 3)]


def test_warm_up_without_insightface_does_not_crash():
    def missing():
        raise ImportError("insightface")
    FaceFactor(InMemoryFaceStore(), SimpleNamespace(_model=missing)).warm_up()


# --- through the API: enroll, then log in with the face -------------------------------------------------


class Password(MockFactor):
    name = "password"


def test_login_with_face_through_the_api(monkeypatch):
    monkeypatch.setenv("SELECTOR", "fixed")  # password, then face: a predictable order
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    assert create_tables(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    login_store = LoginStore(fakeredis.FakeRedis(decode_responses=True))

    def override_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_store] = lambda: login_store
    clear_registry()
    register(Password())
    register(FaceFactor(SqlFaceStore(sessions), FakeEmbedder()))
    try:
        client = TestClient(app)
        session = client.post("/auth/register", json={"username": "alice"}).json()["session"]
        auth = {"Authorization": f"Bearer {session}"}
        assert client.post("/auth/enroll/face/finish", json={"payload": {"frames": ["alice"] * 8}},
                           headers=auth).json()["done"]

        started = client.post("/auth/login/start", json={"username": "alice", "client": {"has_camera": True}}).json()
        assert started["factors"] == ["password", "face"]
        login_id = started["login_id"]
        step = client.post(f"/auth/login/{login_id}/verify", json={"factor": "password", "payload": {"mock_accept": True}}).json()
        assert step["next"]["challenge"]["frames_needed"] == 18
        done = client.post(f"/auth/login/{login_id}/verify", json={"factor": "face", "payload": {"frames": ["alice"] * 15}}).json()
        assert done["status"] == "authenticated"

        with sessions() as db:
            row = db.scalars(select(Attempt).where(Attempt.factor == "face")).one()
            assert row.accepted and row.score > 0.8 and row.condition == "laptop_normal"
            assert row.context["factor"]["liveness_passed"] is True and row.context["factor"]["template"] == "laptop"
    finally:
        app.dependency_overrides.clear()
        clear_registry()

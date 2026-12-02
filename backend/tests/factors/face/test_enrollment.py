"""Face enrollment (week 5): the rules (enrollment.py), the template store (storage.py) and the factor.

The model is replaced by FakeEmbedder, which turns made-up frame strings into FrameResults with
synthetic embeddings, so these tests run everywhere in milliseconds. The real model path is covered
by test_pipeline.py (marked `model`) and the enroll_check.py experiment.
"""

import asyncio

import fakeredis
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import create_tables, get_db
from app.core.login_store import LoginStore, get_store
from app.factors.base import LoginContext, MockFactor, clear_registry, register
from app.factors.face.enrollment import ENROLL_FRAMES, MIN_CONSISTENCY, build_template
from app.factors.face.factor import FaceFactor
from app.factors.face.pipeline import FrameError, FrameResult, similarity
from app.factors.face.storage import InMemoryFaceStore, SqlFaceStore
from app.main import app

USER = "u_0123456789abcdef"
LAPTOP = LoginContext(login_id="enroll-1", device_type="laptop", has_camera=True)
PHONE = LoginContext(login_id="enroll-2", device_type="phone", has_camera=True)
PHONE_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"

_rng = np.random.default_rng(7)
PEOPLE = {name: v / np.linalg.norm(v) for name, v in (("alice", _rng.normal(size=512)), ("bob", _rng.normal(size=512)))}


def embedding(person: str) -> np.ndarray:
    """Another frame of the same person: their vector plus a little noise (frame-to-frame similarity ~0.9)."""
    noise = _rng.normal(size=512)
    vector = PEOPLE[person] + 0.3 * noise / np.linalg.norm(noise)
    return vector / np.linalg.norm(vector)


def frame(token: str) -> FrameResult:
    """"alice" = usable frame of alice in normal light; "alice:dim" = in dim light; "no_face", "blurry" = refused."""
    person, _, light = token.partition(":")
    if person not in PEOPLE:
        return FrameResult(None, person)
    return FrameResult(embedding(person), None, brightness=40.0 if light == "dim" else 150.0, det_score=0.9)


class FakeEmbedder:
    """Stands in for pipeline.FaceEmbedder: the "frames" are tokens like "alice" or "no_face"."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    def analyse_frames(self, frames):
        self.calls += 1
        if self.error:
            raise self.error
        return [frame(f) for f in frames]


def run(coro):
    return asyncio.run(coro)


# --- the enrollment rules ------------------------------------------------------------------------


def test_good_frames_give_a_normalised_template():
    outcome = build_template([frame("alice")] * 8)
    assert outcome.ok and outcome.reason is None and outcome.n_used == 8
    assert np.linalg.norm(outcome.template) == pytest.approx(1.0)
    assert similarity(outcome.template, PEOPLE["alice"]) > 0.9


def test_too_few_usable_frames():
    outcome = build_template([frame("alice")] * 4 + [frame("no_face")] * 3 + [frame("blurry")])
    assert (outcome.ok, outcome.reason, outcome.n_used) == (False, "too_few_good_frames", 4)
    assert outcome.problems == {"no_face": 3, "blurry": 1}  # to tell the user what to fix


def test_dim_light_is_refused():
    outcome = build_template([frame("alice:dim")] * 8)
    assert (outcome.reason, outcome.brightness) == ("too_dark", 40.0)


def test_light_is_judged_on_the_median():
    # One dark frame among bright ones (a blink, a shadow) does not refuse the enrollment.
    assert build_template([frame("alice:dim")] + [frame("alice")] * 7).ok


def test_someone_walking_into_view_is_dropped():
    outcome = build_template([frame("alice")] * 6 + [frame("bob")] * 2)
    assert outcome.ok and outcome.n_used == 6 and outcome.problems == {"inconsistent": 2}
    assert similarity(outcome.template, PEOPLE["alice"]) > 0.9
    assert similarity(outcome.template, PEOPLE["bob"]) < MIN_CONSISTENCY


def test_half_and_half_two_people_is_refused():
    # Against the MEAN of both people every frame looks similar; against the other frames it does not.
    outcome = build_template([frame("alice")] * 4 + [frame("bob")] * 4)
    assert (outcome.ok, outcome.reason) == (False, "too_few_good_frames")


# --- template store -----------------------------------------------------------------------------------


def test_sql_store_keeps_one_template_per_device_type():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    assert create_tables(engine)
    store = SqlFaceStore(sessionmaker(bind=engine, expire_on_commit=False))
    assert store.templates(USER) == {}

    first, second = embedding("alice"), embedding("alice")
    store.save(USER, "laptop", first, 8)
    store.save(USER, "phone", second, 6)
    saved = store.templates(USER)
    assert set(saved) == {"laptop", "phone"}
    assert saved["laptop"].dtype == np.float32 and saved["laptop"].shape == (512,)
    assert np.allclose(saved["laptop"], first, atol=1e-6)  # float32 keeps ~7 digits: plenty for cosine

    store.save(USER, "laptop", second, 7)  # enrolling again replaces
    assert np.allclose(store.templates(USER)["laptop"], second, atol=1e-6)
    assert store.templates("u_other") == {}


def test_store_refuses_a_wrong_size_vector():
    with pytest.raises(ValueError):
        InMemoryFaceStore().save(USER, "laptop", np.ones(128), 8)


# --- the factor -------------------------------------------------------------------------------------


@pytest.fixture
def store():
    return InMemoryFaceStore()


def test_enroll_start_tells_the_browser_how_to_capture(store):
    settings = run(FaceFactor(store, FakeEmbedder()).enroll_start(USER, PHONE))
    assert settings["frames_needed"] == ENROLL_FRAMES and settings["fps"] == 3
    assert settings["device_type"] == "phone"


def test_enrollment_saves_a_template_for_this_device_type(store):
    factor = FaceFactor(store, FakeEmbedder())
    assert run(factor.is_enrolled(USER)) is False
    result = run(factor.enroll_finish(USER, {"frames": ["alice"] * 8}, LAPTOP))
    assert (result.done, result.remaining, result.reason) == (True, 0, None)
    assert run(factor.is_enrolled(USER)) is True
    assert set(store.templates(USER)) == {"laptop"}

    run(factor.enroll_finish(USER, {"frames": ["alice"] * 8}, PHONE))
    assert set(store.templates(USER)) == {"laptop", "phone"}


def test_refused_enrollment_saves_nothing(store):
    factor = FaceFactor(store, FakeEmbedder())
    result = run(factor.enroll_finish(USER, {"frames": ["alice:dim"] * 8}, LAPTOP))
    assert (result.done, result.reason) == (False, "too_dark")
    assert store.templates(USER) == {}


@pytest.mark.parametrize("payload", [
    {},
    {"frames": "alice"},
    {"frames": ["alice"] * 4},  # fewer than the 5 good frames needed
    {"frames": ["alice"] * 13},  # more than allowed (each frame costs seconds of CPU)
    {"frames": ["alice"] * 7 + [123]},
    ["alice"] * 8,
])
def test_bad_payloads_never_reach_the_model(store, payload):
    embedder = FakeEmbedder()
    result = run(FaceFactor(store, embedder).enroll_finish(USER, payload, LAPTOP))
    assert (result.done, result.reason) == (False, "bad_payload")
    assert embedder.calls == 0


def test_undecodable_frame_is_bad_payload(store):
    factor = FaceFactor(store, FakeEmbedder(error=FrameError("frame is not valid base64")))
    assert run(factor.enroll_finish(USER, {"frames": ["x"] * 8}, LAPTOP)).reason == "bad_payload"


def test_missing_model_is_reported_not_crashed(store):
    factor = FaceFactor(store, FakeEmbedder(error=ImportError("No module named 'insightface'")))
    assert run(factor.enroll_finish(USER, {"frames": ["alice"] * 8}, LAPTOP)).reason == "model_unavailable"


def test_not_selected_at_login_before_week_6(store):
    factor = FaceFactor(store, FakeEmbedder())
    assert factor.is_available(LAPTOP) is False
    result = run(factor.verify(USER, {"frames": []}, LAPTOP))
    assert (result.accepted, result.error) == (False, "unavailable")


# --- through the API: register -> enroll a face on a phone ------------------------------------------


class Password(MockFactor):
    name = "password"


def test_enroll_a_face_through_the_api():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    assert create_tables(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def override_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    face_store = SqlFaceStore(sessions)
    app.dependency_overrides[get_db] = override_db
    sessions_store = LoginStore(fakeredis.FakeRedis(decode_responses=True))  # one Redis for all requests
    app.dependency_overrides[get_store] = lambda: sessions_store
    clear_registry()
    register(Password())
    register(FaceFactor(face_store, FakeEmbedder()))
    try:
        client = TestClient(app, headers={"User-Agent": PHONE_UA})
        account = client.post("/auth/register", json={"username": "alice"}).json()
        auth = {"Authorization": f"Bearer {account['session']}"}

        settings = client.post("/auth/enroll/face/start", json={"client": {"has_camera": True}}, headers=auth).json()
        assert settings["device_type"] == "phone"  # from the User-Agent
        done = client.post("/auth/enroll/face/finish", json={"payload": {"frames": ["alice"] * 8}}, headers=auth)
        assert done.json() == {"done": True, "remaining": 0, "reason": None}
        assert set(face_store.templates(account["user_id"])) == {"phone"}
    finally:
        app.dependency_overrides.clear()
        clear_registry()

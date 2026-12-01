"""Passkey login (week 6): PasskeyFactor.start / verify.

Every test first registers a SoftAuthenticator (a software "device" with a real P-256 key), then logs
in with it, so py_webauthn checks real signatures. Challenges live in fakeredis.
"""

import asyncio

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import create_tables, get_db
from app.core.login_store import LoginStore, get_store
from app.core.models import Attempt
from app.factors.base import LoginContext, MockFactor, clear_registry, register
from app.factors.passkey.challenges import ChallengeStore
from app.factors.passkey.config import PasskeySettings
from app.factors.passkey.factor import PasskeyFactor
from app.factors.passkey.storage import InMemoryPasskeyStore, SqlPasskeyStore
from app.main import app
from tests.factors.passkey.soft_authenticator import SoftAuthenticator

ORIGIN = "http://localhost:5173"
SETTINGS = PasskeySettings(rp_id="localhost", rp_name="TrustAuth", origins=(ORIGIN,))
USER = "u_0123456789abcdef"


def run(coro):
    return asyncio.run(coro)


def ctx(login_id="login-1", webauthn=True):
    return LoginContext(login_id=login_id, device_type="laptop", webauthn_supported=webauthn)


@pytest.fixture
def store():
    s = InMemoryPasskeyStore()
    s.names[USER] = "alice"
    return s


@pytest.fixture
def factor(store):
    return PasskeyFactor(store=store, challenges=ChallengeStore(fakeredis.FakeRedis(decode_responses=True)),
                         settings=SETTINGS)


def enroll(factor, device=None, user=USER):
    device = device or SoftAuthenticator()
    options = run(factor.enroll_start(user, ctx("enroll")))["options"]
    assert run(factor.enroll_finish(user, {"credential": device.create(options, ORIGIN)}, ctx("enroll"))).done
    return device


def login(factor, device, user=USER, login_id="login-1", origin=ORIGIN, **get_args):
    options = run(factor.start(user, ctx(login_id)))["options"]
    return run(factor.verify(user, {"credential": device.get(options, origin, **get_args)}, ctx(login_id)))


# --- start ------------------------------------------------------------------------------------------


def test_start_gives_options(factor):
    enroll(factor)
    options = run(factor.start(USER, ctx()))["options"]
    assert options["rpId"] == "localhost" and options["userVerification"] == "required"
    assert len(options["challenge"]) >= 43


def test_unknown_user_gets_the_same_looking_options(factor):
    enroll(factor)
    real = run(factor.start(USER, ctx("a")))["options"]
    decoy = run(factor.start("unknown", ctx("b")))["options"]  # the core's decoy for unknown usernames
    assert real.keys() == decoy.keys()
    assert real["allowCredentials"] == decoy["allowCredentials"] == []  # nothing reveals who has passkeys


def test_available_only_with_webauthn(factor):
    assert factor.is_available(ctx(webauthn=True)) is True
    assert factor.is_available(ctx(webauthn=False)) is False


# --- verify: success ----------------------------------------------------------------------------------


def test_login_succeeds_and_counter_is_stored(factor, store):
    device = enroll(factor)
    result = login(factor, device)
    assert (result.accepted, result.score, result.error) == (True, 1.0, None)
    assert result.context == {"user_verified": True, "backed_up": False}
    assert result.duration_ms == 0  # the core measures it
    assert store.credentials(USER)[0].sign_count == 1
    assert login(factor, device, login_id="login-2").accepted
    assert store.credentials(USER)[0].sign_count == 2


def test_synced_passkey_without_counter(factor):
    device = enroll(factor)
    assert login(factor, device, counter=False).accepted  # counter stays 0: normal for iCloud / Google
    assert login(factor, device, login_id="login-2", counter=False).accepted


def test_second_device_works_too(factor):
    enroll(factor)
    second = SoftAuthenticator()
    enroll(factor, second)
    assert login(factor, second).accepted


# --- verify: the attacks and mistakes ------------------------------------------------------------------


def test_phishing_origin_is_rejected(factor):
    # DESIGN.md §7 passkey_phishing: the victim's device signs the fake site's origin.
    result = login(factor, enroll(factor), origin="https://trustauth-login.example.com")
    assert (result.accepted, result.error) == (False, None)  # rejected: the attempt ran and failed


def test_other_rp_id_is_rejected(factor):
    assert not login(factor, enroll(factor), rp_id="evil.example.com").accepted


def test_no_user_verification_is_rejected(factor):
    assert not login(factor, enroll(factor), user_verified=False).accepted


def test_cloned_key_is_rejected(factor):
    device = enroll(factor)
    assert login(factor, device).accepted  # counter 1
    assert login(factor, device, login_id="login-2").accepted  # counter 2
    clone = login(factor, device, login_id="login-3", sign_count=2)  # a copy of the key repeats a value
    assert (clone.accepted, clone.error) == (False, None)


def test_another_accounts_passkey_is_rejected(factor, store):
    enroll(factor)
    store.names["u_bob"] = "bob"
    bobs_device = enroll(factor, user="u_bob")
    result = login(factor, bobs_device)  # alice's login, bob's passkey
    assert (result.accepted, result.error) == (False, None)


def test_wrong_key_for_the_credential_id_is_rejected(factor):
    device = enroll(factor)
    forger = SoftAuthenticator()
    forger.credential_id = device.credential_id  # knows the ID (it is not secret), not the private key
    assert not login(factor, forger).accepted


def test_replayed_response_is_refused(factor):
    device = enroll(factor)
    options = run(factor.start(USER, ctx()))["options"]
    credential = device.get(options, ORIGIN)
    assert run(factor.verify(USER, {"credential": credential}, ctx())).accepted
    replay = run(factor.verify(USER, {"credential": credential}, ctx()))
    assert (replay.accepted, replay.error) == (False, "timeout")  # the challenge was used up


def test_challenge_belongs_to_one_login(factor):
    device = enroll(factor)
    options = run(factor.start(USER, ctx("login-A")))["options"]
    result = run(factor.verify(USER, {"credential": device.get(options, ORIGIN)}, ctx("login-B")))
    assert result.error == "timeout"


def test_response_for_another_challenge_is_rejected(factor):
    result = login(factor, enroll(factor), challenge="QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE")
    assert (result.accepted, result.error) == (False, None)


def test_not_enrolled(factor):
    options = run(factor.start(USER, ctx()))["options"]
    result = run(factor.verify(USER, {"credential": SoftAuthenticator().get(options, ORIGIN)}, ctx()))
    assert result.error == "not_enrolled"


@pytest.mark.parametrize(("name", "error"), [
    ("NotAllowedError", "cancelled"),  # user closed the prompt (or it timed out in the browser)
    ("AbortError", "cancelled"),
    ("NotSupportedError", "unavailable"),  # "I can't use passkey right now" on the login page
    ("SecurityError", "unavailable"),
    ("SomethingElse", "bad_payload"),
])
def test_browser_errors(factor, name, error):
    enroll(factor)
    run(factor.start(USER, ctx()))
    result = run(factor.verify(USER, {"client_error": name}, ctx()))
    assert (result.accepted, result.error, result.context) == (False, error, {})


@pytest.mark.parametrize("payload", [{}, {"credential": "x"}, {"credential": {"id": "x"}}, ["credential"]])
def test_malformed_payloads(factor, payload):
    enroll(factor)
    run(factor.start(USER, ctx()))
    assert run(factor.verify(USER, payload, ctx())).error == "bad_payload"


# --- SQL store ------------------------------------------------------------------------------------------


def test_sql_store_records_use():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    assert create_tables(engine)
    store = SqlPasskeyStore(sessionmaker(bind=engine, expire_on_commit=False))
    factor = PasskeyFactor(store=store, challenges=ChallengeStore(fakeredis.FakeRedis(decode_responses=True)),
                           settings=SETTINGS)
    device = enroll(factor)
    assert login(factor, device).accepted
    assert store.credentials(USER)[0].sign_count == 1


# --- through the API: register, enroll a passkey, log in with it ----------------------------------------


class Password(MockFactor):
    name = "password"


def test_full_login_with_a_real_passkey(monkeypatch):
    monkeypatch.setenv("SELECTOR", "fixed")  # password first, then passkey: a predictable order
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    assert create_tables(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    redis = fakeredis.FakeRedis(decode_responses=True)

    def override_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_store] = lambda: LoginStore(redis)
    clear_registry()
    register(Password())
    register(PasskeyFactor(store=SqlPasskeyStore(sessions), challenges=ChallengeStore(redis), settings=SETTINGS))
    try:
        client = TestClient(app)
        session = client.post("/auth/register", json={"username": "alice"}).json()["session"]
        auth = {"Authorization": f"Bearer {session}"}
        device = SoftAuthenticator()
        options = client.post("/auth/enroll/passkey/start", json={"client": {}}, headers=auth).json()["options"]
        client.post("/auth/enroll/passkey/finish", json={"payload": {"credential": device.create(options, ORIGIN)}},
                    headers=auth)

        started = client.post("/auth/login/start", json={"username": "alice", "client": {"webauthn_supported": True}}).json()
        assert started["factors"] == ["password", "passkey"]
        login_id = started["login_id"]
        step = client.post(f"/auth/login/{login_id}/verify",
                           json={"factor": "password", "payload": {"mock_accept": True}}).json()
        assert step["next"]["factor"] == "passkey"
        credential = device.get(step["next"]["challenge"]["options"], ORIGIN)
        done = client.post(f"/auth/login/{login_id}/verify",
                           json={"factor": "passkey", "payload": {"credential": credential}}).json()
        assert done["status"] == "authenticated"

        with sessions() as db:
            row = db.scalars(select(Attempt).where(Attempt.factor == "passkey")).one()
            assert (row.accepted, row.score, row.context["factor"]) == (True, 1.0, {"user_verified": True, "backed_up": False})
            assert row.duration_ms >= 0
    finally:
        app.dependency_overrides.clear()
        clear_registry()

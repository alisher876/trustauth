"""The logins table (core/login_log.py) and GET /admin/logins (admin page), week 6.

Same setup as test_week4_core.py: SQLite + fakeredis + mock password and passkey factors.
"""

from datetime import timedelta

from app.core.models import LoginRecord, utc_now
from tests.test_week4_core import ADMIN, client, db_session, login, store  # noqa: F401 (pytest fixtures)


def logins(client):
    response = client.get("/admin/logins", headers=ADMIN)
    assert response.status_code == 200
    return response.json()["logins"]


def test_successful_login_is_recorded_with_its_reasons(client):
    client.post("/auth/register", json={"username": "alice"})
    login(client)
    [entry] = logins(client)
    assert (entry["status"], entry["username"], entry["passed"], entry["failed"]) == ("authenticated", "alice",
                                                                                       ["password", "passkey"], [])
    assert entry["risk"] == {"level": "medium", "points": 3, "reasons": ["new_device", "unknown_network"]}
    selection = entry["selection"]
    assert selection["selector"] == "fixed" and selection["plan"] == ["password", "passkey"] and selection["k"] == 2
    assert set(selection["usable"]) == {"password", "passkey"}
    assert entry["context"]["device_type"] == "laptop" and entry["context"]["browser"].startswith("Chrome")
    assert [a["factor"] for a in entry["attempts"]] == ["password", "passkey"]
    assert all(a["accepted"] for a in entry["attempts"]) and entry["duration_ms"] >= 0


def test_denied_login(client):
    client.post("/auth/register", json={"username": "alice"})
    login_id = client.post("/auth/login/start", json={"username": "alice"}).json()["login_id"]
    for _ in range(2):  # rejected, retried, rejected again: no spare factor left (both are in the plan) -> denied
        client.post(f"/auth/login/{login_id}/verify", json={"factor": "password", "payload": {"mock_accept": False}})
    [entry] = logins(client)
    assert (entry["status"], entry["passed"], entry["failed"]) == ("denied", [], ["password"])
    assert [(a["factor"], a["accepted"], a["error"]) for a in entry["attempts"]] == [("password", False, None)] * 2
    assert entry["finished_at"] is not None


def test_unknown_username_and_open_and_abandoned_logins(client, db_session):
    client.post("/auth/register", json={"username": "alice"})
    client.post("/auth/login/start", json={"username": "mallory"})  # unknown username
    client.post("/auth/login/start", json={"username": "alice"})  # started, never finished
    with db_session() as db:  # make one login older than the 10-minute Redis lifetime
        old = db.query(LoginRecord).filter(LoginRecord.user_id.is_not(None)).one()
        old.started_at = utc_now() - timedelta(minutes=11)
        db.commit()
    by_user = {e["username"]: e for e in logins(client)}
    assert by_user[None]["user_id"] is None and by_user[None]["attempts"] == []  # the name tried is not stored
    assert by_user[None]["status"] == "in_progress"
    assert by_user["alice"]["status"] == "abandoned"


def test_newest_first_and_limit(client):
    client.post("/auth/register", json={"username": "alice"})
    for _ in range(3):
        client.post("/auth/login/start", json={"username": "alice"})
    entries = logins(client)
    assert [e["started_at"] for e in entries] == sorted((e["started_at"] for e in entries), reverse=True)
    assert len(client.get("/admin/logins?limit=2", headers=ADMIN).json()["logins"]) == 2


def test_admin_logins_needs_the_token(client):
    assert client.get("/admin/logins").status_code == 403

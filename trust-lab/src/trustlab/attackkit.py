"""Attack kit v1 (week 8): shared pieces for the scripted attacks in trust-lab/scripts/attack_*.py.

Every attack goes through the platform's normal REST API (docs/interface.md §7), exactly like a browser,
so what is measured is the real system: risk score, selector, factors, attempt log.

Safety (CLAUDE.md §8, §13; attack-protocol.md): the client REFUSES any target that is not this computer
(localhost / 127.0.0.1 / ::1). There is no option to turn that off. Only test accounts are created.

Labels: before each block of attempts the kit sets the study label (PUT /admin/study-label, interface §7),
so every attempt row carries is_genuine / attack_type / study_session_id, and clears it afterwards.
The results are then read back from the attempt log (GET /admin/attempts.csv), the same data the trust
table is built from.

Standard library only (urllib), so the kit adds no dependency.
"""

from __future__ import annotations

import csv
import io
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class NotLocalError(ValueError):
    """The target is not this computer: attacks run only against our own local system."""


def check_local(base_url: str) -> str:
    """Return base_url without a trailing slash, or raise NotLocalError."""
    host = urlparse(base_url).hostname
    if host not in LOCAL_HOSTS:
        raise NotLocalError(f"refusing to attack {host!r}: only {sorted(LOCAL_HOSTS)} are allowed")
    return base_url.rstrip("/")


@dataclass
class ApiError(Exception):
    status: int
    detail: str

    def __str__(self) -> str:
        return f"HTTP {self.status}: {self.detail}"


class Client:
    """The platform's REST API, as a browser uses it, plus the researcher endpoints."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000", admin_token: str = "dev", timeout: float = 30) -> None:
        self.base_url = check_local(base_url)
        self.admin_token = admin_token
        self.timeout = timeout

    def _call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers={
            **({"Content-Type": "application/json"} if data is not None else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                text = response.read().decode()
                is_json = response.headers.get("content-type", "").startswith("application/json")
                return json.loads(text) if is_json else text
        except urllib.error.HTTPError as error:
            raise ApiError(error.code, error.read().decode(errors="replace")) from None

    def _admin(self) -> dict:
        return {"X-Admin-Token": self.admin_token}

    # accounts and enrollment
    def register(self, username: str) -> str:
        return self._call("POST", "/auth/register", {"username": username})["session"]

    def enroll(self, session: str, factor: str, payload: dict) -> dict:
        headers = {"Authorization": f"Bearer {session}"}
        self._call("POST", f"/auth/enroll/{factor}/start", {"client": {}}, headers)
        return self._call("POST", f"/auth/enroll/{factor}/finish", {"payload": payload}, headers)

    def enroll_more(self, session: str, factor: str, payload: dict) -> dict:
        """Another enroll_finish without a new start (keystroke needs 10)."""
        return self._call("POST", f"/auth/enroll/{factor}/finish", {"payload": payload},
                          {"Authorization": f"Bearer {session}"})

    # login
    def start_login(self, username: str) -> dict:
        # A plain laptop browser without camera or WebAuthn: the attacker's script.
        return self._call("POST", "/auth/login/start", {"username": username, "client": {}})

    def verify(self, login_id: str, factor: str, payload: dict) -> dict:
        return self._call("POST", f"/auth/login/{login_id}/verify", {"factor": factor, "payload": payload})

    # researcher endpoints
    def set_label(self, is_genuine: bool, attack_type: str | None, study_session_id: str) -> None:
        self._call("PUT", "/admin/study-label", {"is_genuine": is_genuine, "attack_type": attack_type,
                                                 "study_session_id": study_session_id}, self._admin())

    def clear_label(self) -> None:
        self._call("DELETE", "/admin/study-label", headers=self._admin())

    def attempts(self) -> list[dict]:
        return list(csv.DictReader(io.StringIO(self._call("GET", "/admin/attempts.csv", headers=self._admin()))))


def keystroke_rows(attempts: list[dict], login_ids: set[str]) -> list[dict]:
    """The keystroke attempt rows of these logins (one per login: the password was correct)."""
    return [row for row in attempts if row["factor"] == "keystroke" and row["login_id"] in login_ids]


def is_true(value: str) -> bool:
    return str(value).strip().lower() in ("true", "1", "t")


# --- CMU typings -> browser events ------------------------------------------------------------------


def cmu_events(vector: list[float]) -> list[dict]:
    """One CMU typing [H.k0, DD.k0.k1, UD.k0.k1, H.k1, ..., H.kn] (seconds) -> browser key events (ms).

    Inverse of the backend's features.py: down(0) = 0, up(k) = down(k) + H.k, down(k+1) = down(k) + DD.
    Keys get opaque labels k1..kn like screens/keystroke.ts. (UD is implied: UD = DD - H.)
    """
    if len(vector) % 3 != 1:
        raise ValueError(f"a CMU typing has 3n - 2 values, got {len(vector)}")
    n_keys = (len(vector) + 2) // 3
    events, down = [], 0.0
    for k in range(n_keys):
        hold = vector[3 * k]
        events.append({"key": f"k{k + 1}", "type": "down", "t": round(down * 1000, 1)})
        events.append({"key": f"k{k + 1}", "type": "up", "t": round((down + hold) * 1000, 1)})
        if k + 1 < n_keys:
            down += vector[3 * k + 1]  # DD
    return events

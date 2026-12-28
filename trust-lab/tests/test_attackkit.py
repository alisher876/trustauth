"""Attack kit v1 (week 8): local-only guard and CMU typing -> browser events."""

import pytest

from trustlab.attackkit import Client, NotLocalError, check_local, cmu_events, keystroke_rows


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:8000/", "http://[::1]:8000"])
def test_local_targets_are_allowed(url):
    assert check_local(url) == url.rstrip("/")


@pytest.mark.parametrize("url", ["https://example.com", "http://192.168.1.10:8000", "http://localhost.evil.com",
                                 "http://10.0.0.1", "https://trustauth.ngrok.app"])
def test_anything_else_is_refused(url):
    with pytest.raises(NotLocalError):
        check_local(url)
    with pytest.raises(NotLocalError):
        Client(url)


def features(events):
    """The backend's feature order (features.py), recomputed here: H, DD, UD per key, in seconds."""
    keys = {}
    for e in events:
        keys.setdefault(e["key"], {})[e["type"]] = e["t"] / 1000
    order = sorted(keys.values(), key=lambda k: k["down"])
    out = []
    for i, k in enumerate(order):
        out.append(k["up"] - k["down"])
        if i + 1 < len(order):
            out += [order[i + 1]["down"] - k["down"], order[i + 1]["down"] - k["up"]]
    return out


def test_cmu_typing_round_trip():
    # 3 keys: H0=0.1, DD01=0.25, UD01=0.15, H1=0.25, DD12=0.2, UD12=-0.05 (key 3 pressed before key 2 is
    # released, as fast typists do), H2=0.12. In CMU, UD = DD - H always holds.
    vector = [0.1, 0.25, 0.15, 0.25, 0.2, -0.05, 0.12]
    events = cmu_events(vector)
    assert [e["key"] for e in events] == ["k1", "k1", "k2", "k2", "k3", "k3"]
    assert features(events) == pytest.approx(vector, abs=1e-4)


def test_cmu_vector_length_is_checked():
    with pytest.raises(ValueError):
        cmu_events([0.1, 0.2])


def test_keystroke_rows_of_these_logins_only():
    rows = [{"factor": "password", "login_id": "a"}, {"factor": "keystroke", "login_id": "a"},
            {"factor": "keystroke", "login_id": "b"}]
    assert keystroke_rows(rows, {"a"}) == [{"factor": "keystroke", "login_id": "a"}]

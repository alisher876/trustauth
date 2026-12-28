"""Attack: imposter_typing with CMU typings, end to end through OUR running system (attack-protocol.md).

The keystroke attack of the protocol needs volunteers (weeks 12-15). Until then, this script runs the same
attack with the CMU Keystroke data (Killourhy & Maxion, 2009), where every subject typed ".tie5Roanl":

    for each victim (a CMU subject):
        register a test account, password ".tie5Roanl", keystroke enrollment with the victim's first 10 typings
        genuine:   the victim's typings from 201 on (later sessions, like keystroke_baseline.py: typings
                   from the enrollment session would look unrealistically similar) -> is_genuine=true
        imposter:  one of the first 5 typings of each of several other subjects (like the baseline)
                   -> is_genuine=false, attack_type="imposter_typing"
    every login goes through POST /auth/login/start + /verify (password + keystroke timings), like a browser
    results are read back from the attempt log: the keystroke row of each login

Unlike scripts/keystroke_baseline.py (offline, numbers only), this checks the WHOLE chain: the browser
payload format, enrollment, the stored profile, the factor's score and threshold, the attempt log.

Before running:
    backend: FACTOR_MODE=real SELECTOR=fixed python backend/scripts/dev_server.py
             (real keystroke factor; fixed selector = password is always the first factor)
    the CMU file in datasets/cmu-keystroke/ (git-ignored)

    python trust-lab/scripts/attack_keystroke_imposter.py --victims 10 --admin-token dev
Results: printed, and data/attacks/keystroke-imposter-<time>.json (git-ignored).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "trust-lab" / "src"))

from trustlab.attackkit import ApiError, Client, cmu_events, is_true, keystroke_rows  # noqa: E402
from trustlab.metrics import eer  # noqa: E402

DEFAULT_DATA = REPO_ROOT / "datasets" / "cmu-keystroke" / "DSL-StrongPasswordData.csv"
OUT = REPO_ROOT / "data" / "attacks"
CMU_PASSWORD = ".tie5Roanl"
ENROLL = 10
GENUINE_FROM = 200  # typings 201-400 are the baseline's genuine test set (keystroke_baseline.py GENUINE_TEST)
IMPOSTER_REPS = 5  # imposters use one of their first 5 typings, as in the baseline


def load(path: Path) -> dict[str, list[list[float]]]:
    """subject -> typings in the order they were typed (same as keystroke_baseline.py)."""
    data = pd.read_csv(path)
    features = [c for c in data.columns if c.startswith(("H.", "DD.", "UD."))]
    return {s: data.loc[data["subject"] == s].sort_values(["sessionIndex", "rep"])[features].to_numpy(float).tolist()
            for s in sorted(data["subject"].unique())}


def login_with_typing(client: Client, username: str, typing: list[float]) -> str | None:
    """One login: password + timings. Returns the login_id, or None if password was not the first factor."""
    start = client.start_login(username)
    if start["next"]["factor"] != "password":
        return None
    client.verify(start["login_id"], "password", {"password": CMU_PASSWORD, "keystroke": {"events": cmu_events(typing)}})
    return start["login_id"]


def setup_victim(client: Client, username: str, typings: list[list[float]]) -> None:
    session = client.register(username)
    result = client.enroll(session, "password", {"password": CMU_PASSWORD})
    if not result.get("done"):
        raise RuntimeError(f"password not set for {username}: {result}")
    first = client.enroll(session, "keystroke", {"password": CMU_PASSWORD, "keystroke": {"events": cmu_events(typings[0])}})
    if first.get("remaining") != ENROLL - 1:
        raise RuntimeError(f"keystroke enrollment did not start for {username} (is FACTOR_MODE=real?): {first}")
    for typing in typings[1:ENROLL]:
        result = client.enroll_more(session, "keystroke", {"password": CMU_PASSWORD, "keystroke": {"events": cmu_events(typing)}})
    if not result.get("done"):
        raise RuntimeError(f"keystroke enrollment not finished for {username}: {result}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="the backend (local only)")
    parser.add_argument("--admin-token", default="dev")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--victims", type=int, default=10)
    parser.add_argument("--genuine", type=int, default=10, help="genuine logins per victim")
    parser.add_argument("--genuine-from", type=int, default=GENUINE_FROM, help="index of the first genuine typing")
    parser.add_argument("--imposters", type=int, default=10, help="imposter subjects per victim (1 typing each)")
    args = parser.parse_args()

    client = Client(args.base_url, args.admin_token)  # refuses anything that is not this computer
    typings = load(args.data)
    subjects = list(typings)
    run = datetime.now(timezone.utc).strftime("%m%d%H%M%S")
    session_id = f"ATK-KS-{run}"
    genuine_ids, imposter_ids, skipped = set(), set(), 0
    started = time.perf_counter()

    try:
        for v, victim in enumerate(subjects[:args.victims]):
            username = f"atk-ks-{victim.lower()}-{run}"
            client.clear_label()  # enrollment is not an attempt; keep it unlabelled
            setup_victim(client, username, typings[victim])

            client.set_label(True, None, session_id)
            for typing in typings[victim][args.genuine_from:args.genuine_from + args.genuine]:
                login_id = login_with_typing(client, username, typing)
                if login_id is None:
                    skipped += 1
                else:
                    genuine_ids.add(login_id)

            client.set_label(False, "imposter_typing", session_id)
            others = [s for s in subjects if s != victim]
            for k in range(args.imposters):
                imposter = others[(v + k) % len(others)]  # a different set of imposters for every victim
                login_id = login_with_typing(client, username, typings[imposter][(v + k) % IMPOSTER_REPS])
                if login_id is None:
                    skipped += 1
                else:
                    imposter_ids.add(login_id)
            print(f"victim {victim}: done", flush=True)
    except ApiError as error:
        sys.exit(f"API error: {error}. Is the backend running with FACTOR_MODE=real and the admin token right?")
    finally:
        try:
            client.clear_label()
        except ApiError:
            pass

    attempts = client.attempts()
    genuine = keystroke_rows(attempts, genuine_ids)
    imposter = keystroke_rows(attempts, imposter_ids)
    scored = [r for r in genuine + imposter if not r["error"]]
    g_scores = [float(r["score"]) for r in genuine if not r["error"]]
    i_scores = [float(r["score"]) for r in imposter if not r["error"]]
    frr = statistics.mean(not is_true(r["accepted"]) for r in genuine if not r["error"])
    attack_success = statistics.mean(is_true(r["accepted"]) for r in imposter if not r["error"])
    rate, threshold = eer(g_scores, i_scores)
    result = {
        "study_session_id": session_id, "victims": args.victims, "genuine_logins": len(genuine),
        "imposter_logins": len(imposter), "errors": len(genuine) + len(imposter) - len(scored),
        "skipped_not_password_first": skipped,
        "frr_at_server_threshold": round(frr, 4), "attack_success_at_server_threshold": round(attack_success, 4),
        "eer": round(rate, 4), "eer_threshold": round(threshold, 4),
        "minutes": round((time.perf_counter() - started) / 60, 1),
    }
    print(json.dumps(result, indent=2))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"keystroke-imposter-{run}.json"
    path.write_text(json.dumps({**result, "genuine_scores": g_scores, "imposter_scores": i_scores}, indent=2))
    print(f"written: {path}")


if __name__ == "__main__":
    main()

"""Attack: credential_stuffing against OUR running system (attack-protocol.md, factor: password).

    setup      N test accounts with strong random passwords
               + try to create accounts with passwords FROM the leaked list: the password factor must refuse
               them ("leaked"), which is why the protocol's "leaked-password accounts" cannot exist in
               normal registration
    attack     the top K passwords of the leaked list against every account, one login each, labelled
               is_genuine=false, attack_type="credential_stuffing"
    measure    success = a password attempt row with accepted=true (from the attempt log);
               also how many attempts per second the server answered (is there rate limiting?)

Before running:
    backend: FACTOR_MODE=real SELECTOR=fixed LEAKED_PASSWORDS_PATH=datasets/leaked-passwords/top-100000.txt
             python backend/scripts/dev_server.py
    python trust-lab/scripts/attack_credential_stuffing.py --accounts 10 --top 100 --admin-token dev
Results: printed, and data/attacks/credential-stuffing-<time>.json (git-ignored).
The leaked list is a public common-password list; no real person's credentials are used.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "trust-lab" / "src"))

from trustlab.attackkit import ApiError, Client, is_true  # noqa: E402

DEFAULT_LIST = REPO_ROOT / "datasets" / "leaked-passwords" / "top-100000.txt"
OUT = REPO_ROOT / "data" / "attacks"


def top_passwords(path: Path, k: int) -> list[str]:
    """The first k entries of the list (most common first), skipping empty lines."""
    words = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            word = line.strip()
            if word:
                words.append(word)
            if len(words) == k:
                break
    return words


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="the backend (local only)")
    parser.add_argument("--admin-token", default="dev")
    parser.add_argument("--list", type=Path, default=DEFAULT_LIST)
    parser.add_argument("--accounts", type=int, default=10)
    parser.add_argument("--top", type=int, default=100, help="how many leaked passwords to try per account")
    args = parser.parse_args()

    client = Client(args.base_url, args.admin_token)  # refuses anything that is not this computer
    leaked = top_passwords(args.list, args.top)
    run = datetime.now(timezone.utc).strftime("%m%d%H%M%S")
    session_id = f"ATK-CS-{run}"

    try:
        client.clear_label()
        # Setup 1: strong random passwords (24 URL-safe characters, never in any list).
        accounts = []
        for i in range(args.accounts):
            username = f"atk-cs-{i}-{run}"
            result = client.enroll(client.register(username), "password", {"password": secrets.token_urlsafe(18)})
            if not result.get("done"):
                sys.exit(f"could not set a strong password: {result} (is FACTOR_MODE=real?)")
            accounts.append(username)
        # Setup 2: leaked passwords must be refused at registration.
        refused = 0
        candidates = [w for w in leaked if len(w) >= 8][:args.accounts]  # long enough for the length rule
        for i, word in enumerate(candidates):
            result = client.enroll(client.register(f"atk-cs-leak-{i}-{run}"), "password", {"password": word})
            refused += result.get("reason") == "leaked"

        # Attack.
        client.set_label(False, "credential_stuffing", session_id)
        login_ids, skipped = set(), 0
        started = time.perf_counter()
        for username in accounts:
            for word in leaked:
                start = client.start_login(username)
                if start["next"]["factor"] != "password":
                    skipped += 1
                    continue
                client.verify(start["login_id"], "password", {"password": word})
                login_ids.add(start["login_id"])
        seconds = time.perf_counter() - started
    except ApiError as error:
        sys.exit(f"API error: {error}. Is the backend running with FACTOR_MODE=real and the admin token right?")
    finally:
        try:
            client.clear_label()
        except ApiError:
            pass

    rows = [r for r in client.attempts() if r["factor"] == "password" and r["login_id"] in login_ids]
    successes = sum(is_true(r["accepted"]) for r in rows)
    result = {
        "study_session_id": session_id, "accounts": len(accounts), "passwords_tried_per_account": len(leaked),
        "attempts": len(rows), "successes": successes,
        "attack_success": round(successes / len(rows), 4) if rows else None,
        "leaked_passwords_refused_at_registration": f"{refused}/{len(candidates)}",
        "skipped_not_password_first": skipped,
        "attempts_per_second": round(len(rows) / seconds, 1) if seconds else None,
        # Reaching this line means no attempt was refused (a 429 or lockout would have stopped the script above).
        "every_attempt_answered": True,
    }
    print(json.dumps(result, indent=2))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"credential-stuffing-{run}.json"
    path.write_text(json.dumps(result, indent=2))
    print(f"written: {path}")


if __name__ == "__main__":
    main()

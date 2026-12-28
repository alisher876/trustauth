# Attack kit v1 (M1, week 8)

Scripted attacks from [`attack-protocol.md`](attack-protocol.md), run **against our own running system**
through its normal REST API, exactly as a browser would. What is measured is therefore the whole chain:
risk score, selector, factor, attempt log. Results are read back from the attempt log, the same data the
trust table is built from.

| File | What it is |
|---|---|
| [`src/trustlab/attackkit.py`](../src/trustlab/attackkit.py) | API client (standard library only), **local-only guard**, study labels, reading the log; CMU typing → browser key events |
| [`scripts/attack_credential_stuffing.py`](../scripts/attack_credential_stuffing.py) | `credential_stuffing` (password) |
| [`scripts/attack_keystroke_imposter.py`](../scripts/attack_keystroke_imposter.py) | `imposter_typing` (keystroke), with CMU typings until the volunteers do it |
| [`tests/test_attackkit.py`](../tests/test_attackkit.py) | guard, CMU round trip (events → the backend's features give back the CMU vector) |

## Safety

- `Client` **refuses every target except this computer** (`localhost`, `127.0.0.1`, `::1`). There is no
  switch to turn this off. `http://localhost.evil.com`, LAN addresses and ngrok addresses are refused too
  (tested).
- Only test accounts are created (`atk-cs-…`, `atk-ks-…`). The leaked list is a public common-password
  list; CMU typings are a public research dataset.
- Run the attacks against a **separate database** so test accounts never mix with study data:
  `DATABASE_URL=sqlite:///.../data/attack-test.sqlite3` (any file under `data/`, git-ignored).

## How to run

```bash
# terminal 1 (Git Bash, from the repository root): a backend just for the attacks
# port 8001, its own database file, real factors, password always the first factor
DATABASE_URL="sqlite:///$(pwd -W)/data/attack-test.sqlite3?check_same_thread=false" \
PORT=8001 FACTOR_MODE=real SELECTOR=fixed ADMIN_TOKEN=dev \
LEAKED_PASSWORDS_PATH=datasets/leaked-passwords/top-100000.txt \
.venv/Scripts/python backend/scripts/dev_server.py

# terminal 2
.venv/Scripts/python trust-lab/scripts/attack_credential_stuffing.py --base-url http://127.0.0.1:8001 --accounts 10 --top 100
.venv/Scripts/python trust-lab/scripts/attack_keystroke_imposter.py  --base-url http://127.0.0.1:8001 --victims 20
```

Afterwards delete `data/attack-test.sqlite3` (test accounts only).

Why `SELECTOR=fixed`: these attacks test **one factor** (password, keystroke). With the fixed selector
the password is always asked first, so every scripted login reaches it. (The selector itself is compared
in the simulator, M4.)

Results: printed, and saved in `data/attacks/` (git-ignored). Every attempt row has
`study_session_id = ATK-CS-…` / `ATK-KS-…`, `is_genuine`, `attack_type`, so `evaluate.py log` and the
trust table use them like any other labelled data.

## First results (week 8, 24 Dec, laptop, dev server)

### credential_stuffing (password)

| | Result |
|---|---|
| Accounts with strong random passwords | 10 |
| Leaked passwords tried per account | top 100 of the list (1,000 attempts) |
| **Attack success** | **0 / 1,000 = 0 %** (target ≤ 5 %: met) |
| Leaked passwords refused at registration | 10 / 10 (`reason: "leaked"`) |
| Attempts the server answered | all, ~4.6 per second |

**Findings:**
1. The protocol's second group ("accounts with a leaked password") **cannot be created**: registration
   refuses every leaked password. That is the result: the registration check closes this attack for
   listed passwords. (A test-only switch to allow them is not worth adding: it would only measure argon2.)
2. **No rate limiting:** 1,000 wrong passwords in ~3.5 minutes were all answered. The risk score does
   raise the number of factors after failed passwords (3+ failures → +2 risk points), but nothing slows the
   attacker down. Recommendation to M3/M4 (weeks 9–11): a per-account limit (e.g. 10 wrong passwords in 15
   minutes → wait), then repeat this test and report attempts until the limit applies.

### imposter_typing (keystroke), CMU typings through the system

| | Result |
|---|---|
| Victims (CMU subjects s002 …) | 20, each enrolled with their first 10 typings through the Account API |
| Genuine logins | 200 (typings 201–210 of each victim: later sessions, like the offline baseline) |
| Imposter logins | 200 (10 other subjects per victim, one of their first 5 typings) |
| Errors | 0 |
| **Attack success at the server threshold 0.29** | **25.0 %** (target ≤ 5 %: not met, as expected for keystroke alone) |
| Genuine rejected at 0.29 (FRR) | 18.5 % |
| **EER** (threshold) | **22.0 %** (0.307) |

**Findings:**
1. **The end-to-end result agrees with the offline baseline** (week 7: per-subject EER 23.0 %, pooled
   27.8 % at 10 typings). So the browser payload, enrollment, stored profile, scoring and log all work as
   designed: no loss between "the model" and "the system".
2. Keystroke alone is a weak factor (one in four imposters who know the password pass), which the trust
   table will show. It is in shadow mode (decisions.md D6): it is measured but does not decide logins yet.
3. A first run that took genuine typings 11–20 (the same session as enrollment) gave EER 11 %: typings
   from the enrollment session are too similar to it. Genuine tests must come from **later sessions**; for
   volunteers: enroll on one day, test on another.
4. Two `internal` password results appeared in an earlier run (argon2 failed for a reason other than a
   wrong password) and did not come back in 1,600 later password attempts. The password factor now logs the
   reason; watch for it.

## Next (weeks 9–11)

- `mfa_fatigue` and `qr_relay` scripts once phone approval has its WebSocket and rate limit (M2, week 9).
- `printed_photo` / `screen_replay`: manual, with the face factor and volunteers (protocol cards).
- Trust score v1: build the table from the attempt log of the pilot + these attack rows.

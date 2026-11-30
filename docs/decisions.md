# Decisions

Project decisions that change the plan in `CLAUDE.md`, with the reason. Newest first.

---

## D4: Selection engine v1 (2026-11-30, M4)

**Decision.** Logins use the **adaptive** selector by default (`backend/app/engine/selection.py`):

```
score(f) = trust(f, condition) × context_fit(f) − repetition_penalty(f)
pick k factors one by one at random, P(f) ∝ score^4, × 0.2 if f's category is already in the plan
```

| Setting | Value | Why |
|---|---|---|
| `trust` | `trust-lab/output/trust_table.json` (M1); missing condition → factor average; missing factor → 0.5 | interface §8 |
| `context_fit` | face in dim light 0.5; no camera / no WebAuthn 0 | face works worse in dim light (face/DESIGN §4); the measured trust table will refine it |
| `repetition_penalty` | 0.15 × share of the user's last 5 logins (same condition) that used the factor | spreads choices over time |
| `SHARPNESS` | 4 | strong factors are clearly preferred (trust 0.9 vs 0.6 → about 5× more likely), never certain |
| `DIVERSITY_FACTOR` | 0.2 | two factors of one category (passkey + phone approval, both "have") become rare |
| randomness | `random.SystemRandom` (the OS's secure generator) | an attacker must not be able to predict the next plan |

The other three selectors exist for the comparison study (`SELECTOR=fixed|random|greedy` in `.env`):
fixed = always the same order, random = ignores trust, greedy = always the k strongest. Every attempt row
logs `selector` and, in `context.selection`, each candidate's score, the selection time and the trust-table
version.

**Why weighted random, not "the best k".** Greedy is the strongest per login but fully predictable
(entropy 0): an attacker prepares for exactly those factors. Uniform random is unpredictable but ignores
trust. The adaptive selector sits between them; the simulator (weeks 8–11) measures where, against the
2015 paper's approach.

**Measured (week 6, placeholder trust table, 30 logins from new browsers):** 10 different factor pairs; in
dim light face dropped from 11/30 to 2/30; selection takes well under 1 ms (target ≤ 200 ms).

**Open for the simulator (weeks 8–11).** The values above are starting points; the simulator compares
average trust, attack success and entropy for different `SHARPNESS` / penalty values.

---

## D3: Risk score v1 and the number of factors per risk level (2026-11-26, M4)

**Decision.** The risk level of a login is computed from its LoginContext with fixed points per warning sign
(`backend/app/engine/risk.py`), and the level sets how many factors are asked for
(`backend/app/engine/selection.py`):

| Warning sign | Points |
|---|---|
| no device cookie for this user (`known_device = false`) | 2 |
| IP never used in a successful login (`network = unknown`) | 1 |
| night, 00:00–05:59 Tashkent | 1 |
| 1–2 failed passwords in 15 min / 3 or more | 1 / 2 |

0–1 points → **low** → 1 factor; 2–3 → **medium** → 2 factors; 4+ → **high** → 3 factors (never more than
the user can use). Every attempt row logs the level, and `context.risk` logs the points and reasons.

**Why.** CLAUDE.md §7 asks for a rule-based v1 where a new device, an unknown network and an unusual hour
raise the risk, with low 1–2, medium 2, high 2–3 factors. Fixed points are easy to test, explain and defend.
The device weighs most because the device/browser and the IP were the most useful signals in the
risk-based authentication study we cite (Wiefling et al., 2019); phones change IP often, so the network
alone keeps a login at low. Taking the lower end for low (1 factor) is what makes the system adaptive
for a returning user on their own device; the upper end for high (3) uses the most of what is enrolled.

**Open for the team / supervisor.** Whether low should be 2 factors (always multi-factor). It is one
constant (`FACTORS_FOR_RISK`). v2 ideas: the user's own usual hours instead of a fixed night window.

**Related fix.** Behind the Vite proxy (and ngrok) the backend saw the proxy's IP for every login, so
"known network" was always true after the first login. The browser's address now comes from
`X-Forwarded-For`, trusting exactly `TRUSTED_PROXY_HOPS` proxies (1 = Vite, 2 = ngrok + Vite), so a browser
cannot fake a known network by sending its own header.

---

## D2: Datasets are used for evaluation and tuning only (2026-11-24)

**Decision.** Datasets are used **before** the system runs, to test the pretrained models and choose
their settings (method, number of enrollment samples, threshold). They are never stored as users, never
used at runtime, and never used to train models (see D1).

| Factor | Dataset | Used for | Owner |
|---|---|---|---|
| Face recognition | **LFW** (Labeled Faces in the Wild): 13,233 photos, 5,749 people, public | FAR / FRR / EER of ArcFace on our pipeline; choose the face threshold | M2 + M1, week 6 |
| Face liveness (optional) | **CelebA-Spoof** (public); CASIA-FASD, Replay-Attack, OULU-NPU only if the licence request is signed in time | Attack success of a pretrained anti-spoofing model; its threshold | M2 + M1, weeks 8–15 |
| Keystroke | **CMU Keystroke Benchmark** (Killourhy & Maxion 2009): 51 people × 400 typings of one password | Compare detectors, choose number of enrollment typings and threshold (baseline done: EER 0.096) | M3 + M1 |

Password, passkey and phone approval need no dataset. (Password keeps its leaked-password list check; that is
a list lookup, not a model or an evaluation dataset.)

**How datasets are used:** run the dataset through **our own factor code** (e.g. LFW photos through the face
`verify()` pipeline), not only through the bare model, so the numbers describe our system. Volunteer results
(weeks 16–19) are then compared with the dataset results.

**Rules:** datasets live in `datasets/` (git-ignored) and are never committed; every dataset is cited in the
report and used under its licence.

---

## D1: Pretrained models only, no model training (2026-11-24)

**Decision.** The team does not train or fine-tune neural networks. Biometric factors use **pretrained**
models, run as they are.

| Factor | Model | Pretrained by | Runs |
|---|---|---|---|
| Face | Face detector (RetinaFace, InsightFace `buffalo_l`) | InsightFace | at enrollment and login |
| Face | **ArcFace** (ResNet-50), 512-number face embedding | InsightFace | at enrollment and login |
| Face | MediaPipe Face Landmarker (478 face points → eye aspect ratio → blink) | Google | at login |
| Face (optional) | Pretrained anti-spoofing model (e.g. MiniFASNet, or InsightFace 2.1's built-in liveness if suitable) | its authors | at login |
| Keystroke | No pretrained model. A per-user statistical profile (scaled Manhattan: mean and spread of each timing), computed from the user's 10 enrollment typings | — | profile made at enrollment, compared at login |

**Why.** Training needs large datasets, GPUs and time the team does not have (4 students, part-time,
21 weeks), and our own model would not beat published pretrained ones. The project's contribution is
*measuring* trustworthiness on a working system, which pretrained models support fully.

**Note on keystroke.** Computing a user's own typing profile at enrollment is not model training: it takes
milliseconds, needs no dataset, and plays the same role as storing a face template.

**Supervisor request (week 3).** The supervisor asked for ML / neural networks and datasets in face
recognition and keystroke. This is covered by: two pretrained neural networks in face (ArcFace, MediaPipe),
optionally a third for anti-spoofing; classical ML for keystroke (One-Class SVM and Isolation Forest are
compared in the CMU experiment); and the datasets in D2 for evaluation.

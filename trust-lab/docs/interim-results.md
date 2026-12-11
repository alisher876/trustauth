# Interim results (progress defense, project week 7)

M1, Trust Measurement Lab. What has been **measured** so far, what is still a **placeholder**, and what each
number will be used for. Datasets and outputs live in `datasets/` and `data/evaluation/` (git-ignored).

---

## 1. Keystroke rhythm on CMU (measured, week 7)

`python trust-lab/scripts/keystroke_baseline.py`: 51 subjects, Killourhy & Maxion (2009) protocol, scored
with **our factor's own scoring** (scaled Manhattan, score normalised per user, `keystroke/DESIGN.md` §4;
code `trustlab/keystroke.py`).

| Enrollment typings N | Per-subject EER (paper statistic) | Pooled EER [95 % CI], one global threshold | EER threshold | FAR / FRR at score ≥ 0.25 |
|---|---|---|---|---|
| 10 | 23.0 % ± 13.9 % | **27.8 %** [27.2, 28.4] | 0.295 | 38.5 % / 14.7 % |
| 20 | 19.7 % ± 12.3 % | **23.5 %** [22.9, 24.0] | 0.285 | 31.3 % / 13.3 % |
| 50 | 15.4 % ± 10.6 % | **19.2 %** [18.7, 19.8] | 0.277 | 24.3 % / 13.8 % |
| 200 | **9.6 %** ± 6.9 % | 11.2 % [10.9, 11.7] | 0.321 | 22.9 % / 4.7 % |

**What it shows:**
1. **Protocol check passed:** 9.6 % per-subject EER at N = 200 is exactly the paper's value for this
   detector, so the data handling and the detector are correct.
2. **With a realistic enrollment (10–20 typings) keystroke is a weak factor:** pooled EER 24–28 %. Its
   accuracy sub-score would be about **0.72**, the lowest of all factors. This is a result, not a failure:
   the trust table will show it and the engine will rarely rely on keystroke.
3. **The pooled EER is higher than the per-subject EER** (27.8 vs 23.0 % at N = 10) because the deployed
   factor uses **one threshold for everyone**; the paper tunes a threshold per person, which a real
   system cannot do. Our number is the honest one for the trust table.
4. **Recommendation to M3:** the starting threshold 0.25 accepts 38.5 % of imposters at N = 10. The EER
   point is **~0.29**: use that as the start, then tune on volunteer data (weeks 12–15).
5. More enrollment typings help clearly (28 → 19 % from 10 to 50). Option to discuss: update the profile
   with accepted logins (DESIGN.md §3), so N grows with use.

Limit: CMU volunteers all typed one fixed password (`.tie5Roanl`) many times in a lab; our users type their
own password. Volunteer data (weeks 16–19) replaces these numbers in the trust table.

## 2. Face (partly measured)

| What | Result | Source |
|---|---|---|
| Same face vs other people (sample photos, real model) | same 0.93–0.99, others 0.01–0.09 | `face/experiments/README.md`, `face/DESIGN.md` |
| Same face, darkened to 30 % | 0.93–0.94, light correctly reported as "dim" | same |
| ArcFace speed on a laptop CPU | 0.9–3.3 s per frame; 3 frames analysed per login | same |
| **Blink liveness (week 7)**, still photo repeated 18 times | face in 18/18 frames, eyes open (EAR 0.315), 0 blinks → **rejected** | `face/liveness.py` |
| Blink check speed | ~30 ms per frame, ~0.55 s for 18 frames | same |
| **LFW EER and threshold** | **not run yet:** `datasets/lfw-sample/` is empty. Needs LFW + `face/experiments/lfw_scores.py` (M2) → `scripts/face_baseline.py` (M1) | open, before week 9 |

Not measured yet: how often a genuine user's blink is missed (FRR caused by liveness), on our webcams,
laptop and phone, normal and dim light. That is the first pilot test (weeks 8–11).

## 3. Adaptive engine (measured, M4)

| What | Result |
|---|---|
| Factor selection time | < 2 ms (target ≤ 200 ms) |
| 30 new-browser logins, adaptive selector | 10 different factor pairs |
| Face chosen in dim light | 11/30 → 2/30 (context fit 0.5) |

## 4. What is still a placeholder

- **Trust table** (`output/trust_table.json`, version `placeholder-v0`): every factor ≈ 0.68. The first
  measured version comes from the pilot (weeks 8–11); trust v2 after attack rounds (weeks 12–15).
- Attack success rates: no attack round run yet (attack kit weeks 8–11, rounds weeks 12–15).
- Usability and availability sub-scores: need the user study.

## 5. Data hygiene

Rows that are never research data are now filtered out by `validate_attempts()`: logins made in demo
mode (`context.selection.demo`, simulated context) and capture-only keystroke rows
(`context.factor.capture_only`). Rows without a study label were already excluded.

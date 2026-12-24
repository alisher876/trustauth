"""Keystroke model v1: scaled Manhattan per user (keystroke/DESIGN.md §4).

Pure functions (no database, no I/O), so every step can be unit-tested and the Trust Lab can use the
same scoring (trust-lab/src/trustlab/keystroke.py does the same on CMU data).

    fit:      mean mu_i and mean absolute deviation a_i of every feature over the user's samples
    anomaly:  d(x) = sum_i |x_i - mu_i| / a_i                 (0 = exactly the user's average)
    d_ref:    median leave-one-out anomaly of the user's own samples (how unusual the user is to
              themselves: some people type very consistently, some do not)
    score:    exp(-ln2 * d / d_ref)                            (1 = perfect, 0.5 = typical, 0.25 = twice as unusual)
    accept:   score >= threshold (0.29: the EER point of Doniyor's CMU run at 10 typings, week 7)

Why d_ref: it puts every user on the same 0..1 scale, so ONE global threshold works for everybody and
the Trust Lab can compute a pooled EER from FactorResult.score alone.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

ENROLL_SAMPLES = 10  # typings at enrollment (DESIGN.md §3: more is too tiring; CMU EER 0.229 at 10)
THRESHOLD = 0.29  # accept if score >= this; EER point at 10 typings (trust-lab/docs/interim-results.md §1)
MIN_DEVIATION = 0.001  # seconds (1 ms, the browser's timing resolution is 0.1 ms); stops a feature the user typed
# almost identically every time from dominating the distance. The Trust Lab uses 1e-9 on CMU data,
# where the floor never applies: the smallest per-user deviation in CMU (10 typings, 51 users) is 2.2 ms.
MIN_D_REF = 0.001  # same guard for a user whose samples are all identical (only happens in tests)


class ModelError(ValueError):
    """The samples cannot form a model (too few, different lengths)."""


@dataclass(frozen=True)
class Profile:
    """A user's fitted model: two vectors and one number. Timings only, never characters."""

    mean: list[float]
    deviation: list[float]  # mean absolute deviation per feature, at least MIN_DEVIATION
    d_ref: float  # median leave-one-out anomaly of the user's own samples
    n_samples: int

    @property
    def n_features(self) -> int:
        return len(self.mean)


def _check_samples(samples: list[list[float]], minimum: int) -> None:
    if len(samples) < minimum:
        raise ModelError(f"need at least {minimum} samples, got {len(samples)}")
    lengths = {len(s) for s in samples}
    if len(lengths) != 1:
        raise ModelError(f"samples have different lengths: {sorted(lengths)}")


def _mean_and_deviation(samples: list[list[float]]) -> tuple[list[float], list[float]]:
    """Per-feature mean, and mean absolute deviation from that mean (floored at MIN_DEVIATION)."""
    columns = list(zip(*samples))
    mean = [sum(col) / len(col) for col in columns]
    deviation = [max(MIN_DEVIATION, sum(abs(v - m) for v in col) / len(col)) for col, m in zip(columns, mean)]
    return mean, deviation


def anomaly(mean: list[float], deviation: list[float], sample: list[float]) -> float:
    """Scaled Manhattan distance of one sample from the user's average (higher = less like the user)."""
    if len(sample) != len(mean):
        raise ModelError(f"sample has {len(sample)} features, the model {len(mean)}")
    return sum(abs(x - m) / a for x, m, a in zip(sample, mean, deviation))


def fit(samples: list[list[float]]) -> Profile:
    """Build a user's profile from their enrollment samples (all the same length, at least 3)."""
    _check_samples(samples, minimum=3)
    mean, deviation = _mean_and_deviation(samples)
    # Leave-one-out: fit on all samples but one, score the left-out one; the median is the user's
    # "typical" distance. Scoring a sample against a model that contains it would be too optimistic.
    left_out = []
    for i, sample in enumerate(samples):
        others = samples[:i] + samples[i + 1:]
        m, a = _mean_and_deviation(others)
        left_out.append(anomaly(m, a, sample))
    d_ref = max(MIN_D_REF, statistics.median(left_out))
    return Profile(mean=mean, deviation=deviation, d_ref=d_ref, n_samples=len(samples))


def score(profile: Profile, sample: list[float]) -> tuple[float, float]:
    """(score 0..1, anomaly d) of one login sample. score = exp(-ln2 * d / d_ref)."""
    d = anomaly(profile.mean, profile.deviation, sample)
    return math.exp(-math.log(2) * d / profile.d_ref), d

"""Keystroke scoring as designed for our factor (backend/app/factors/keystroke/DESIGN.md §4), for evaluation.

The Trust Lab evaluates datasets through OUR factor's scoring, not a bare model (decisions.md D2):

    profile  = per-feature mean and mean absolute deviation of the user's enrollment typings
    anomaly  d(x) = sum_i |x_i - mean_i| / mad_i          (scaled Manhattan, Killourhy & Maxion 2009)
    d_ref    = median leave-one-out anomaly of the user's OWN enrollment typings
    score    = exp(-ln 2 * d / d_ref)                      (0..1, higher = more genuine)

A typing as typical as the user's median enrollment typing scores 0.5; twice as unusual 0.25. Dividing by
d_ref puts every user on one scale, so ONE global threshold works for everyone and a pooled EER over all
users is meaningful (that is how the deployed factor will decide).

Pure numpy, no I/O. When M3's real factor exists (weeks 8-11) its score must equal score() here; a test
in the backend should compare them.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MIN_MAD = 1e-9  # a feature that never varied in enrollment must not divide by zero


@dataclass(frozen=True)
class Profile:
    mean: np.ndarray
    mad: np.ndarray
    d_ref: float


def fit_stats(train: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mean and mean absolute deviation per feature (rows = typings, columns = timing features)."""
    train = np.asarray(train, dtype=float)
    mean = train.mean(axis=0)
    mad = np.abs(train - mean).mean(axis=0)
    return mean, np.maximum(mad, MIN_MAD)


def anomaly(samples: np.ndarray, mean: np.ndarray, mad: np.ndarray) -> np.ndarray:
    """Scaled Manhattan distance of each sample to the profile (higher = less like the user)."""
    return (np.abs(np.atleast_2d(samples) - mean) / mad).sum(axis=1)


def leave_one_out_reference(train: np.ndarray) -> float:
    """Median anomaly of each enrollment typing against a profile fitted on the OTHER typings."""
    train = np.asarray(train, dtype=float)
    if len(train) < 3:
        raise ValueError("need at least 3 enrollment typings")
    values = []
    for j in range(len(train)):
        mean, mad = fit_stats(np.delete(train, j, axis=0))
        values.append(anomaly(train[j], mean, mad)[0])
    return float(np.median(values))


def fit(train: np.ndarray) -> Profile:
    mean, mad = fit_stats(train)
    return Profile(mean, mad, max(leave_one_out_reference(train), MIN_MAD))


def score(profile: Profile, samples: np.ndarray) -> np.ndarray:
    """FactorResult.score for each sample: exp(-ln 2 * d / d_ref), in 0..1."""
    return np.exp(-np.log(2) * anomaly(samples, profile.mean, profile.mad) / profile.d_ref)

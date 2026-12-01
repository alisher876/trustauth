"""Face baseline on LFW (week 6): EER with a confidence interval, and the threshold chosen by
10-fold cross-validation, the standard LFW protocol.

Input: one row per LFW pair with columns fold (0-9), label (genuine / imposter), score (0..1),
written by the face owner's experiments/lfw_scores.py (docs/decisions.md D2).

Why cross-validation: a threshold chosen on the same pairs it is then tested on looks better than it
is (it is fitted to them). So for each fold k: choose the threshold on the other 9 folds, then measure
FAR and FRR on fold k, which the threshold has never seen. The mean and spread over the 10 folds is
what the report quotes. The threshold to DEPLOY is then chosen once on all pairs.

fast_eer() gives the same answer as metrics.eer() (a test checks this) but sorts instead of looping, so
1000 bootstrap resamples of 6000 pairs take seconds instead of hours.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from trustlab.evaluation import threshold_at_far


def rates_at(genuine: np.ndarray, imposter: np.ndarray, threshold: float) -> tuple[float, float]:
    """(FAR, FRR) at one threshold: accept when score >= threshold."""
    return float(np.mean(imposter >= threshold)), float(np.mean(genuine < threshold))


def fast_eer(genuine: Sequence[float], imposter: Sequence[float]) -> tuple[float, float]:
    """EER and its threshold, same rule as metrics.eer (smallest |FAR - FRR|, report the mean), in O(n log n)."""
    g = np.sort(np.asarray(genuine, dtype=float))
    i = np.sort(np.asarray(imposter, dtype=float))
    if g.size == 0 or i.size == 0:
        raise ValueError("need genuine and imposter scores")
    thresholds = np.append(np.unique(np.concatenate([g, i])), np.inf)
    far = (i.size - np.searchsorted(i, thresholds, side="left")) / i.size  # imposters with score >= t
    frr = np.searchsorted(g, thresholds, side="left") / g.size  # genuine with score < t
    k = int(np.argmin(np.abs(far - frr)))
    return float((far[k] + frr[k]) / 2), float(thresholds[k])


def eer_ci(genuine: Sequence[float], imposter: Sequence[float], n_resamples: int = 1000,
           confidence: float = 0.95, seed: int = 0) -> tuple[float, float]:
    """Percentile bootstrap CI of the EER: resample genuine and imposter pairs separately (keeps the 50/50 design)."""
    g, i = np.asarray(genuine, dtype=float), np.asarray(imposter, dtype=float)
    rng = np.random.default_rng(seed)
    values = [fast_eer(rng.choice(g, g.size), rng.choice(i, i.size))[0] for _ in range(n_resamples)]
    alpha = (1 - confidence) / 2
    low, high = np.quantile(values, [alpha, 1 - alpha])
    return float(low), float(high)


def _split(rows: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    return (rows.loc[rows["label"] == "genuine", "score"].to_numpy(float),
            rows.loc[rows["label"] == "imposter", "score"].to_numpy(float))


def cross_validate(pairs: pd.DataFrame, target_far: float = 0.001) -> pd.DataFrame:
    """One row per fold: thresholds chosen on the OTHER folds, rates measured on this fold.

    Columns: fold, n, eer_threshold, accuracy (at the EER threshold, the usual LFW number),
    far_threshold (lowest threshold with FAR <= target on the training folds), test_far, test_frr.
    """
    if "fold" not in pairs.columns or pairs["fold"].nunique() < 2:
        raise ValueError("need a 'fold' column with at least 2 folds")
    rows = []
    for fold in sorted(pairs["fold"].unique()):
        train_g, train_i = _split(pairs[pairs["fold"] != fold])
        test_g, test_i = _split(pairs[pairs["fold"] == fold])
        _, t_eer = fast_eer(train_g, train_i)
        t_far, _ = threshold_at_far(train_i, target_far, train_g)
        far_eer, frr_eer = rates_at(test_g, test_i, t_eer)
        far_t, frr_t = rates_at(test_g, test_i, t_far)
        correct = np.sum(test_g >= t_eer) + np.sum(test_i < t_eer)
        rows.append({"fold": int(fold), "n": test_g.size + test_i.size, "eer_threshold": t_eer,
                     "accuracy": correct / (test_g.size + test_i.size), "far_at_eer_threshold": far_eer,
                     "frr_at_eer_threshold": frr_eer, "far_threshold": t_far, "test_far": far_t, "test_frr": frr_t})
    return pd.DataFrame(rows)


def baseline_summary(pairs: pd.DataFrame, target_far: float = 0.001, n_resamples: int = 1000) -> dict:
    """Everything the report needs for one set of pairs (e.g. all LFW pairs, or those passing our checks)."""
    genuine, imposter = _split(pairs)
    rate, threshold = fast_eer(genuine, imposter)
    low, high = eer_ci(genuine, imposter, n_resamples=n_resamples)
    deploy, far_there = threshold_at_far(imposter, target_far, genuine)
    folds = cross_validate(pairs, target_far)
    return {
        "n_genuine": int(genuine.size),
        "n_imposter": int(imposter.size),
        "eer": rate,
        "eer_ci": (low, high),
        "eer_threshold": threshold,
        "cv_accuracy": (float(folds["accuracy"].mean()), float(folds["accuracy"].std(ddof=1))),
        "target_far": target_far,
        "deploy_threshold": deploy,
        "far_at_deploy": far_there,
        "frr_at_deploy": float(np.mean(genuine < deploy)),
        "cv_test_far": (float(folds["test_far"].mean()), float(folds["test_far"].std(ddof=1))),
        "cv_test_frr": (float(folds["test_frr"].mean()), float(folds["test_frr"].std(ddof=1))),
        "folds": folds,
    }

"""Tests for trustlab.crossval and scripts/face_baseline.py on synthetic LFW-like pairs."""

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from trustlab.crossval import baseline_summary, cross_validate, eer_ci, fast_eer, rates_at
from trustlab.metrics import eer


def lfw_like(seed=0, folds=10, per_half=300, gap=0.45):
    """10 folds x (300 genuine + 300 imposter) scores; genuine around 0.15 + gap, imposter around 0.15."""
    rng = np.random.default_rng(seed)
    rows = []
    for fold in range(folds):
        rows += [{"fold": fold, "label": "genuine", "score": s} for s in np.clip(rng.normal(0.15 + gap, 0.12, per_half), 0, 1)]
        rows += [{"fold": fold, "label": "imposter", "score": s} for s in np.clip(rng.normal(0.15, 0.08, per_half), 0, 1)]
    return pd.DataFrame(rows)


def test_fast_eer_equals_the_reference_implementation():
    rng = np.random.default_rng(3)
    for _ in range(20):
        g, i = rng.random(rng.integers(5, 80)), rng.random(rng.integers(5, 80)) * 0.8
        assert fast_eer(g, i) == pytest.approx(eer(g, i))
    assert fast_eer([0.9, 0.8, 0.7, 0.6, 0.3], [0.1, 0.2, 0.4, 0.5, 0.65]) == pytest.approx((0.2, 0.6))


def test_fast_eer_is_fast():
    import time
    pairs = lfw_like()
    g, i = pairs[pairs.label == "genuine"].score, pairs[pairs.label == "imposter"].score
    started = time.perf_counter()
    for _ in range(50):
        fast_eer(g, i)
    assert (time.perf_counter() - started) / 50 < 0.05  # 1000 bootstrap resamples in well under a minute


def test_rates_at():
    assert rates_at(np.array([0.9, 0.3]), np.array([0.5, 0.1]), 0.5) == (0.5, 0.5)


def test_eer_ci_contains_the_eer_and_narrows_with_more_data():
    small, big = lfw_like(folds=2, per_half=50, gap=0.25), lfw_like(gap=0.25)
    def width_and_rate(pairs):
        g, i = pairs[pairs.label == "genuine"].score, pairs[pairs.label == "imposter"].score
        low, high = eer_ci(g, i, n_resamples=300)
        rate = fast_eer(g, i)[0]
        assert low <= rate <= high
        return high - low
    assert width_and_rate(big) < width_and_rate(small)


def test_cross_validation_holds_each_fold_out():
    pairs = lfw_like()
    folds = cross_validate(pairs, target_far=0.01)
    assert list(folds["fold"]) == list(range(10)) and (folds["n"] == 600).all()
    assert folds["accuracy"].between(0.9, 1.0).all()
    assert folds["test_far"].mean() < 0.03  # held-out FAR near the 1 % target


def test_cross_validation_needs_folds():
    with pytest.raises(ValueError):
        cross_validate(lfw_like(folds=1))


def test_baseline_summary():
    summary = baseline_summary(lfw_like(), target_far=0.001, n_resamples=200)
    assert (summary["n_genuine"], summary["n_imposter"]) == (3000, 3000)
    assert summary["eer_ci"][0] <= summary["eer"] <= summary["eer_ci"][1]
    assert summary["far_at_deploy"] <= 0.001
    assert summary["deploy_threshold"] > summary["eer_threshold"]  # stricter than EER: security first
    assert summary["frr_at_deploy"] >= summary["eer"]  # ... paid for with more rejected genuine users


def test_script_end_to_end(tmp_path):
    pairs = lfw_like(gap=0.4)
    pairs["quality1"] = np.where(np.arange(len(pairs)) % 3 == 0, "too_small", "ok")
    pairs["quality2"] = "ok"
    pairs.to_csv(tmp_path / "face_scores.csv", index=False)

    script = Path(__file__).resolve().parents[1] / "scripts" / "face_baseline.py"
    spec = importlib.util.spec_from_file_location("face_baseline", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    import sys
    argv = sys.argv
    sys.argv = ["face_baseline.py", str(tmp_path / "face_scores.csv"), "--resamples", "100", "--out", str(tmp_path / "out")]
    try:
        module.main()
    finally:
        sys.argv = argv

    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "all pairs" in summary and "both photos pass our quality checks" in summary
    assert "FACE_THRESHOLD = " in summary
    assert (tmp_path / "out" / "det_face-lfw.png").exists()
    assert len(pd.read_csv(tmp_path / "out" / "folds.csv")) == 10

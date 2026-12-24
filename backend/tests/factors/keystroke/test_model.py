"""Keystroke model v1 (scaled Manhattan, keystroke/DESIGN.md §4): every number checked by hand."""

import math

import pytest

from app.factors.keystroke.model import MIN_DEVIATION, ModelError, anomaly, fit, score

# Three typings of a 2-key password: [H.k1, DD.k1.k2, UD.k1.k2, H.k2] in seconds.
SAMPLES = [
    [0.10, 0.20, 0.10, 0.10],
    [0.12, 0.22, 0.10, 0.12],
    [0.14, 0.24, 0.10, 0.14],
]


def test_fit_mean_and_mean_absolute_deviation():
    profile = fit(SAMPLES)
    assert profile.mean == pytest.approx([0.12, 0.22, 0.10, 0.12])
    # |0.10-0.12| + |0.12-0.12| + |0.14-0.12| = 0.04, / 3 samples
    assert profile.deviation[0] == pytest.approx(0.04 / 3)
    # UD was identical every time: deviation 0 -> floored, so it never divides by zero
    assert profile.deviation[2] == MIN_DEVIATION
    assert (profile.n_samples, profile.n_features) == (3, 4)


def test_anomaly_is_scaled_manhattan():
    mean, deviation = [1.0, 2.0], [0.5, 0.25]
    # |1.5-1|/0.5 + |1.5-2|/0.25 = 1 + 2
    assert anomaly(mean, deviation, [1.5, 1.5]) == pytest.approx(3.0)
    assert anomaly(mean, deviation, mean) == 0.0


def test_d_ref_is_the_median_leave_one_out_anomaly():
    profile = fit(SAMPLES)
    # Leave out sample 2 (the middle one): the others are 0.10 / 0.14 etc., mean = sample 2, so d = 0.
    # Leave out sample 1: others mean [0.13, 0.23, 0.10, 0.13], deviation [0.01, 0.01, floor, 0.01]
    #   d = 0.03/0.01 + 0.03/0.01 + 0 + 0.03/0.01 = 9 ; sample 3 is symmetric, also 9. Median of (9, 0, 9) = 9.
    assert profile.d_ref == pytest.approx(9.0)


def test_score_mapping():
    profile = fit(SAMPLES)
    perfect, d0 = score(profile, profile.mean)
    assert (perfect, d0) == (pytest.approx(1.0), 0.0)
    # A sample exactly d_ref away scores 0.5, twice as far 0.25.
    half = [profile.mean[0] + profile.d_ref * profile.deviation[0]] + profile.mean[1:]
    assert score(profile, half)[0] == pytest.approx(0.5)
    quarter = [profile.mean[0] + 2 * profile.d_ref * profile.deviation[0]] + profile.mean[1:]
    assert score(profile, quarter)[0] == pytest.approx(0.25)
    assert math.isclose(score(profile, quarter)[1], 2 * profile.d_ref)


def test_bad_samples_are_refused():
    with pytest.raises(ModelError):
        fit(SAMPLES[:2])  # too few for a leave-one-out reference
    with pytest.raises(ModelError):
        fit(SAMPLES + [[0.1, 0.2]])  # different length
    with pytest.raises(ModelError):
        score(fit(SAMPLES), [0.1, 0.2])

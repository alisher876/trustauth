"""trustlab.keystroke: the factor's scoring (keystroke/DESIGN.md §4) used for the CMU evaluation."""

import numpy as np
import pytest

from trustlab import keystroke


def test_fit_stats_and_anomaly():
    train = np.array([[1.0, 10.0], [3.0, 10.0]])
    mean, mad = keystroke.fit_stats(train)
    assert mean.tolist() == [2.0, 10.0]
    assert mad[0] == 1.0 and mad[1] == keystroke.MIN_MAD  # constant feature: no division by zero
    assert keystroke.anomaly(np.array([4.0, 10.0]), mean, mad).tolist() == [2.0]


def test_leave_one_out_reference_by_hand():
    train = np.array([[0.0], [1.0], [2.0]])
    # leave out 0 -> fit on {1, 2}: mean 1.5, mad 0.5 -> |0 - 1.5| / 0.5 = 3; same for 2; leave out 1 -> 1
    assert keystroke.leave_one_out_reference(train) == pytest.approx(3.0)
    with pytest.raises(ValueError):
        keystroke.leave_one_out_reference(train[:2])


def test_score_scale():
    rng = np.random.default_rng(0)
    train = rng.normal(0.15, 0.03, size=(20, 31))
    profile = keystroke.fit(train)
    assert keystroke.score(profile, profile.mean)[0] == pytest.approx(1.0)  # a perfect match
    # a typing exactly d_ref away scores 0.5, twice as far 0.25
    direction = np.zeros(31)
    direction[0] = profile.d_ref * profile.mad[0]
    assert keystroke.score(profile, profile.mean + direction)[0] == pytest.approx(0.5)
    assert keystroke.score(profile, profile.mean + 2 * direction)[0] == pytest.approx(0.25)


def test_the_same_person_scores_higher_than_someone_else():
    rng = np.random.default_rng(1)
    alice = rng.normal(0.12, 0.01, size=(30, 31))
    bob = rng.normal(0.20, 0.01, size=(5, 31))
    profile = keystroke.fit(alice[:10])
    assert keystroke.score(profile, alice[10:]).mean() > 0.3 > keystroke.score(profile, bob).max()

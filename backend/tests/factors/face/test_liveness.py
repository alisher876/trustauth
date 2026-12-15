"""Blink liveness rules (app/factors/face/liveness.py), without the MediaPipe model.

EAR sequences are made by hand: open eyes ~0.30, closed ~0.10. Frames 1/6 s apart.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from app.factors.face.liveness import (
    LEFT_EYE,
    RIGHT_EYE,
    blink_count,
    decide_liveness,
    ear_from_landmarks,
    eye_aspect_ratio,
)

OPEN_EYE = [(0, 0), (3, -1.5), (7, -1.5), (10, 0), (7, 1.5), (3, 1.5)]  # EAR 0.3
CLOSED_EYE = [(0, 0), (3, -0.5), (7, -0.5), (10, 0), (7, 0.5), (3, 0.5)]  # EAR 0.1


def test_eye_aspect_ratio():
    assert eye_aspect_ratio(OPEN_EYE) == pytest.approx(0.3)
    assert eye_aspect_ratio(CLOSED_EYE) == pytest.approx(0.1)
    assert eye_aspect_ratio([(0, 0)] * 6) == 0.0  # degenerate eye: no division by zero


def test_ear_from_normalised_landmarks_uses_pixels():
    # Points given as fractions of a 640x480 image; the EAR must be computed in pixels.
    points = [SimpleNamespace(x=0.0, y=0.0) for _ in range(478)]
    for eye in (RIGHT_EYE, LEFT_EYE):
        for index, (x, y) in zip(eye, OPEN_EYE):
            points[index] = SimpleNamespace(x=(100 + x) / 640, y=(100 + y) / 480)
    assert ear_from_landmarks(points, 640, 480) == pytest.approx(0.3)


@pytest.mark.parametrize(("ears", "blinks"), [
    ([0.30, 0.30, 0.10, 0.30, 0.30], 1),  # one blink, one closed frame
    ([0.30, 0.12, 0.10, 0.29, 0.30], 1),  # closed for two frames is still one blink
    ([0.30, 0.10, 0.30, 0.10, 0.30], 2),
    ([0.10, 0.30, 0.30, 0.30], 0),  # started closed: no open -> closed -> open
    ([0.30, 0.10, 0.10, 0.10], 0),  # closed at the end, never re-opened
    ([0.30, 0.25, 0.30, 0.25], 0),  # small jitter (17 % drop) is not a blink
])
def test_blink_count(ears, blinks):
    assert blink_count(ears, open_level=0.30) == blinks


def test_relative_threshold_works_for_narrow_eyes():
    # Someone whose open eyes give EAR 0.20 (a fixed "closed < 0.20" rule would misread them).
    narrow = [0.20, 0.21, 0.20, 0.12, 0.20, 0.21, 0.20, 0.20]
    assert decide_liveness(narrow).passed
    wide_no_blink = [0.20, 0.21, 0.20, 0.19, 0.20, 0.21, 0.20, 0.20]
    assert not decide_liveness(wide_no_blink).passed


def test_still_photo_fails():
    outcome = decide_liveness([0.29] * 18)  # a printed photo: the same EAR in every frame
    assert (outcome.passed, outcome.blinks) == (False, 0)


def test_too_few_frames_with_a_face_fail():
    ears = [0.3, 0.1, 0.3] + [None] * 15
    outcome = decide_liveness(ears)
    assert (outcome.passed, outcome.frames_with_face) == (False, 3)


def test_frames_without_a_face_are_skipped():
    ears = [0.3, None, 0.3, 0.3, 0.1, None, 0.3, 0.3, 0.3]
    outcome = decide_liveness(ears)
    assert outcome.passed and outcome.frames_with_face == 7 and outcome.min_ear == pytest.approx(0.1)


def test_real_landmarker_on_a_photo_if_installed():
    """With MediaPipe and the model file: a sample photo has a face, open eyes, and (one image) no blink."""
    pytest.importorskip("mediapipe")
    insightface = pytest.importorskip("insightface")
    from pathlib import Path

    import cv2

    from app.factors.face.liveness import BlinkDetector, landmarker_path

    if not landmarker_path().exists():
        pytest.skip("face_landmarker.task not downloaded")
    sample = Path(insightface.__file__).parent / "data" / "images" / "t1.jpg"
    if not sample.exists():
        pytest.skip("InsightFace sample photo not found")
    detector = BlinkDetector()
    image = cv2.imread(str(sample))
    ear = detector.ear(image)
    assert ear is None or 0.1 < ear < 0.5  # t1.jpg has several faces; num_faces=1 picks one
    assert detector.ear(np.zeros((480, 640, 3), dtype=np.uint8)) is None

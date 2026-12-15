"""Blink liveness (face/DESIGN.md §1, §3), week 7: "did a live person blink during the capture?"

A printed photo or a still picture on a phone screen cannot blink, so verification now requires one.

    every login frame  ->  MediaPipe Face Landmarker (pretrained, 478 face points, ~10-30 ms per frame)
                       ->  eye aspect ratio (EAR) per frame          (Soukupova & Cech, 2016)
                       ->  blink = eyes open -> closed -> open again  (blink_count below)

EAR = (|p2 - p6| + |p3 - p5|) / (2 * |p1 - p4|): the eye's height divided by its width. Open eye ~0.25-0.35,
closed eye well below. The formula and the landmark indices are the ones tested in
experiments/liveness.py (week 1-2).

Why the thresholds are RELATIVE to the person's own open-eye level (and not the fixed 0.20 / 0.25 of the
experiment): open-eye EAR differs between people, glasses and camera angles (0.22 for one person can be
"open", for another "half closed"). We take the person's open level from the same capture (a high
percentile of their EARs) and call the eye
    closed  below CLOSED_RATIO x open level     (eye height dropped by at least 30 %)
    open    above OPEN_RATIO   x open level
Two thresholds with a gap (hysteresis) stop small jitter from counting as blinks.

Limits (honest, for the attack tests): a VIDEO of the person blinking, replayed on a screen, passes this
check. That attack is in the Trust Lab's protocol (screen replay); a pretrained anti-spoofing model is
the optional extra in decisions.md D1.

Pure functions (eye_aspect_ratio, blink_count, decide_liveness) are unit-tested without the model;
BlinkDetector wraps MediaPipe.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# MediaPipe Face Mesh / Face Landmarker indices in the order p1..p6 (experiments/liveness.py).
RIGHT_EYE = (33, 160, 158, 133, 153, 144)
LEFT_EYE = (362, 385, 387, 263, 373, 380)

CLOSED_RATIO = 0.70  # EAR below 70 % of the open level = eye closed
OPEN_RATIO = 0.88  # EAR above 88 % of the open level = eye open again
OPEN_LEVEL_PERCENTILE = 80  # the person's "open eye" EAR: most frames of a capture are open-eyed
MIN_FRAMES_WITH_FACE = 6  # fewer frames with landmarks: we cannot judge a blink -> liveness fails

_REPO_ROOT = Path(__file__).resolve().parents[4]
# The ~4 MB pretrained model file (git-ignored, downloaded by face/experiments/webcam_demo.py or by hand):
# https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task
_MODEL_CANDIDATES = (
    Path("/datasets/models/face_landmarker.task"),  # Docker: ./datasets is mounted at /datasets
    _REPO_ROOT / "datasets" / "models" / "face_landmarker.task",  # running from the repository
)


class LivenessUnavailable(RuntimeError):
    """MediaPipe or its model file is missing: the factor reports `unavailable`, reason model_unavailable."""


@dataclass
class LivenessOutcome:
    passed: bool
    blinks: int
    frames_with_face: int
    open_ear: float | None  # the person's open-eye level in this capture
    min_ear: float | None  # the lowest EAR seen (a blink shows as a dip)


# --- pure functions --------------------------------------------------------------------------------


def eye_aspect_ratio(points: np.ndarray) -> float:
    """EAR of one eye from 6 (x, y) points in PIXELS, in the order p1..p6."""
    p1, p2, p3, p4, p5, p6 = np.asarray(points, dtype=float)
    horizontal = np.linalg.norm(p1 - p4)
    if horizontal == 0:
        return 0.0
    return float((np.linalg.norm(p2 - p6) + np.linalg.norm(p3 - p5)) / (2.0 * horizontal))


def ear_from_landmarks(landmarks, width: int, height: int) -> float:
    """Mean EAR of both eyes. MediaPipe gives x, y in 0..1 of the width / height, so convert to pixels first
    (otherwise the ratio is wrong for a 640x480 image)."""

    def eye(indices):
        return np.array([[landmarks[i].x * width, landmarks[i].y * height] for i in indices])

    return (eye_aspect_ratio(eye(RIGHT_EYE)) + eye_aspect_ratio(eye(LEFT_EYE))) / 2.0


def blink_count(ears: list[float], open_level: float) -> int:
    """Blinks in a sequence of EAR values: open, then closed for >= 1 frame, then open again.

    The sequence must show an open eye first, so a capture that STARTS with closed eyes does not count.
    """
    closed_below = CLOSED_RATIO * open_level
    open_above = OPEN_RATIO * open_level
    blinks = 0
    state = "unknown"
    for ear in ears:
        if ear >= open_above:
            if state == "closed":
                blinks += 1
            state = "open"
        elif ear < closed_below and state == "open":
            state = "closed"
    return blinks


def decide_liveness(ears: list[float | None]) -> LivenessOutcome:
    """Liveness from per-frame EARs (None = no face landmarks in that frame). Passed = at least one blink."""
    seen = [e for e in ears if e is not None]
    if len(seen) < MIN_FRAMES_WITH_FACE:
        return LivenessOutcome(False, 0, len(seen), None, min(seen) if seen else None)
    open_level = float(np.percentile(seen, OPEN_LEVEL_PERCENTILE))
    blinks = blink_count(seen, open_level) if open_level > 0 else 0
    return LivenessOutcome(blinks >= 1, blinks, len(seen), round(open_level, 4), round(min(seen), 4))


# --- the model -------------------------------------------------------------------------------------


def landmarker_path() -> Path:
    """FACE_LANDMARKER_PATH if set, otherwise the first standard location that exists."""
    configured = os.getenv("FACE_LANDMARKER_PATH")
    if configured:
        return Path(configured)
    for candidate in _MODEL_CANDIDATES:
        if candidate.exists():
            return candidate
    return _MODEL_CANDIDATES[-1]


class BlinkDetector:
    """MediaPipe Face Landmarker in IMAGE mode, loaded on first use. One frame at a time (lock)."""

    def __init__(self) -> None:
        self._landmarker = None
        self._lock = threading.Lock()

    def _model(self):
        if self._landmarker is None:
            try:
                from mediapipe.tasks.python import BaseOptions, vision  # optional heavy library
            except ImportError as error:
                raise LivenessUnavailable("mediapipe is not installed") from error
            path = landmarker_path()
            if not path.exists():
                raise LivenessUnavailable(f"face landmarker model not found at {path}")
            options = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(path)),
                                                   running_mode=vision.RunningMode.IMAGE, num_faces=1)
            self._landmarker = vision.FaceLandmarker.create_from_options(options)
        return self._landmarker

    def ear(self, image_bgr: np.ndarray) -> float | None:
        """EAR of the face in one BGR frame (OpenCV order), None if no face was found."""
        import mediapipe as mp  # only reached after _model() succeeded

        rgb = np.ascontiguousarray(image_bgr[:, :, ::-1])  # MediaPipe wants RGB
        with self._lock:
            result = self._model().detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        if not result.face_landmarks:
            return None
        height, width = image_bgr.shape[:2]
        return ear_from_landmarks(result.face_landmarks[0], width, height)

    def check_frames(self, frames: list[str]) -> LivenessOutcome:
        """The verify payload's frames (JPEG data URLs) -> liveness. Raises FrameError on a bad frame."""
        from app.factors.face.pipeline import decode_frame

        self._model()  # raise LivenessUnavailable before any decoding work is wasted
        return decide_liveness([self.ear(decode_frame(frame)) for frame in frames])

    def warm_up(self) -> None:
        self._model()

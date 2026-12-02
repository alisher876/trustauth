"""Face pipeline, week 4: browser camera frame -> face embedding (face/DESIGN.md §2-§4).

    "data:image/jpeg;base64,..."  ->  decode  ->  detect face  ->  quality checks
                                  ->  ArcFace 512-number embedding (+ face brightness)

The real face factor (enrollment week 5, verification week 6) is built on these functions.

The model part (FaceEmbedder) needs InsightFace and the pretrained `buffalo_l` model pack
(docs/decisions.md D1: pretrained only). Everything else is plain numpy/OpenCV and can be
unit-tested without the model.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

# --- settings from face/DESIGN.md --------------------------------------------------------

MAX_FRAME_CHARS = 400_000  # a 640x480 JPEG at quality 0.8 is ~30-60 KB; refuse anything far larger
MIN_FACE_PX = 112  # ArcFace's input size: smaller faces give poor embeddings
MIN_DET_SCORE = 0.6  # detector confidence
MIN_SHARPNESS = 0.01  # edge strength relative to contrast (see sharpness()); lower = blurry (tune in week 5)
MIN_CONTRAST = 3.0  # std of the grey face crop; below this there is no visible detail at all
DIM_BRIGHTNESS = 70.0  # mean V (HSV, 0-255) of the face box below this = "dim" (calibrate weeks 8-11)


class FrameError(ValueError):
    """A frame cannot be decoded. The factor maps this to error "bad_payload"."""


@dataclass
class FrameResult:
    """What one frame gave. `embedding` is None when the frame is not usable; `reason` says why."""

    embedding: np.ndarray | None
    reason: str | None  # None, "no_face", "multiple_faces", "too_small", "low_score", "blurry"
    brightness: float | None = None
    det_score: float | None = None

    @property
    def usable(self) -> bool:
        return self.embedding is not None


# --- decoding ------------------------------------------------------------------------------


def decode_frame(data_url: str) -> np.ndarray:
    """Browser frame ("data:image/jpeg;base64,..." or plain base64) -> BGR image for OpenCV."""
    if not isinstance(data_url, str) or not data_url:
        raise FrameError("frame must be a non-empty string")
    if len(data_url) > MAX_FRAME_CHARS:
        raise FrameError("frame is too large")
    encoded = data_url.split(",", 1)[1] if data_url.startswith("data:") else data_url
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise FrameError("frame is not valid base64") from error
    image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise FrameError("frame is not a readable image")
    return image


def encode_frame(image: np.ndarray, quality: int = 80) -> str:
    """BGR image -> JPEG data URL, exactly what the browser sends (canvas.toDataURL("image/jpeg", 0.8))."""
    ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise FrameError("could not encode image")
    return "data:image/jpeg;base64," + base64.b64encode(buffer.tobytes()).decode("ascii")


# --- measurements on one face --------------------------------------------------------------


def _crop(image: np.ndarray, bbox) -> np.ndarray:
    height, width = image.shape[:2]
    x1, y1, x2, y2 = (int(round(v)) for v in bbox)
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(width, x2), min(height, y2)
    return image[y1:y2, x1:x2]


def face_brightness(image: np.ndarray, bbox) -> float:
    """Mean brightness (V of HSV, 0-255) inside the face box."""
    crop = _crop(image, bbox)
    if crop.size == 0:
        return 0.0
    return float(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 2].mean())


def light_label(brightness: float) -> str:
    return "dim" if brightness < DIM_BRIGHTNESS else "normal"


def sharpness(image: np.ndarray, bbox) -> float:
    """How sharp the face crop is: variance of the Laplacian (edges) / variance of the grey levels.

    Why divide by the variance: dim light lowers BOTH the edges and the overall contrast by the
    same factor, so the ratio stays the same. Without it, a face in dim light would count as
    "blurry" and never reach the light check, which is exactly the condition we must measure.
    Blur removes edges much faster than contrast, so the ratio still drops for blurred faces.
    A crop with almost no contrast (heavy blur, nearly black) has no detail to compare: 0.

    Measured on real faces (week 4): sharp 0.06-0.15, blurred 0.005-0.006, dimmed to 20%: unchanged.
    """
    crop = _crop(image, bbox)
    if crop.size == 0:
        return 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float64)
    if gray.std() < MIN_CONTRAST:
        return 0.0
    return float(cv2.Laplacian(gray, cv2.CV_64F).var() / gray.var())


def quality_problem(image: np.ndarray, faces: list[Any]) -> str | None:
    """The enrollment/verification quality checks of DESIGN.md §2. None = the frame is usable.

    `faces` are detector results with `.bbox` = [x1, y1, x2, y2] and `.det_score`.
    """
    if not faces:
        return "no_face"
    if len(faces) > 1:
        return "multiple_faces"  # someone else in view
    face = faces[0]
    x1, _, x2, _ = face.bbox
    if x2 - x1 < MIN_FACE_PX:
        return "too_small"
    if face.det_score < MIN_DET_SCORE:
        return "low_score"
    if sharpness(image, face.bbox) < MIN_SHARPNESS:
        return "blurry"
    return None


# --- templates and comparison ---------------------------------------------------------------


def normalise(vector: np.ndarray) -> np.ndarray:
    norm = np.linalg.norm(vector)
    if norm == 0:
        raise ValueError("cannot normalise a zero vector")
    return vector / norm


def make_template(embeddings: list[np.ndarray]) -> np.ndarray:
    """Enrollment template = mean of the frames' embeddings, normalised again to length 1."""
    if not embeddings:
        raise ValueError("no embeddings")
    return normalise(np.mean(np.stack(embeddings), axis=0))


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity of two length-1 vectors = their dot product (-1..1)."""
    return float(np.dot(a, b))


# --- the model --------------------------------------------------------------------------------


class FaceEmbedder:
    """InsightFace `buffalo_l` (RetinaFace detector + ArcFace), loaded on first use, CPU only."""

    def __init__(self, det_size: tuple[int, int] = (640, 640)) -> None:
        self.det_size = det_size
        self._app = None

    def _model(self):
        if self._app is None:
            from insightface.app import FaceAnalysis  # imported here: the heavy library is optional

            app = FaceAnalysis(name="buffalo_l", allowed_modules=["detection", "recognition"])
            app.prepare(ctx_id=-1, det_size=self.det_size)  # ctx_id=-1 = CPU
            self._app = app
        return self._app

    def analyse(self, image: np.ndarray) -> FrameResult:
        """One frame: detect, check quality, measure brightness, compute the embedding."""
        faces = self._model().get(image)
        problem = quality_problem(image, faces)
        if problem is not None:
            return FrameResult(None, problem)
        face = faces[0]
        return FrameResult(face.normed_embedding, None, face_brightness(image, face.bbox), float(face.det_score))

    def analyse_frames(self, frames: list[str]) -> list[FrameResult]:
        """The verify()/enroll payload frames -> one FrameResult each. Raises FrameError on a bad frame."""
        return [self.analyse(decode_frame(frame)) for frame in frames]

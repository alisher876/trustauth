"""Tests for the face pipeline (app.factors.face.pipeline).

The pure parts run everywhere. The test marked `model` needs InsightFace and the buffalo_l
model pack (face experiments environment) and is skipped where they are missing.
"""

from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app.factors.face.pipeline import (
    MIN_SHARPNESS,
    FrameError,
    decode_frame,
    encode_frame,
    face_brightness,
    light_label,
    make_template,
    quality_problem,
    sharpness,
    similarity,
)


def checkerboard(size=200, square=10, level=200) -> np.ndarray:
    """A sharp test image: black and grey squares."""
    tiles = (np.indices((size, size)).sum(axis=0) // square) % 2
    return np.dstack([tiles * level] * 3).astype(np.uint8)


def texture(size=200) -> np.ndarray:
    """A detailed test image (smoothed random noise), closer to a real face crop than a checkerboard."""
    noise = np.random.default_rng(0).integers(0, 256, (size, size)).astype(np.uint8)
    return cv2.GaussianBlur(np.dstack([noise] * 3), (5, 5), 1.5)


def face(x1=10, y1=10, x2=190, y2=190, score=0.9):
    return SimpleNamespace(bbox=np.array([x1, y1, x2, y2], dtype=float), det_score=score)


# --- decoding --------------------------------------------------------------------------------


def test_encode_decode_round_trip_like_the_browser():
    image = checkerboard()
    data_url = encode_frame(image)
    assert data_url.startswith("data:image/jpeg;base64,")
    decoded = decode_frame(data_url)
    assert decoded.shape == image.shape
    assert np.abs(decoded.astype(int) - image.astype(int)).mean() < 10  # JPEG is lossy, but close


def test_decode_accepts_plain_base64():
    plain = encode_frame(checkerboard()).split(",", 1)[1]
    assert decode_frame(plain).shape == (200, 200, 3)


@pytest.mark.parametrize("bad", ["", None, "data:image/jpeg;base64,!!!not base64!!!",
                                 "data:image/jpeg;base64,aGVsbG8=",  # valid base64, not an image
                                 "A" * 400_001],
                         ids=["empty", "none", "not-base64", "not-an-image", "too-large"])
def test_decode_rejects_bad_frames(bad):
    with pytest.raises(FrameError):
        decode_frame(bad)


# --- measurements ----------------------------------------------------------------------------


def test_brightness_and_light_label():
    bright = np.full((100, 100, 3), 200, np.uint8)
    dark = np.full((100, 100, 3), 30, np.uint8)
    assert face_brightness(bright, [0, 0, 100, 100]) == pytest.approx(200, abs=1)
    assert light_label(face_brightness(bright, [0, 0, 100, 100])) == "normal"
    assert light_label(face_brightness(dark, [0, 0, 100, 100])) == "dim"


def test_sharpness_drops_when_blurred():
    sharp = texture()
    blurred = cv2.GaussianBlur(sharp, (31, 31), 10)  # almost no detail left
    assert sharpness(sharp, [0, 0, 200, 200]) > MIN_SHARPNESS > sharpness(blurred, [0, 0, 200, 200])


def test_dim_light_is_not_mistaken_for_blur():
    sharp = texture()
    dim = (sharp * 0.25).astype(np.uint8)  # same edges, a quarter of the brightness
    # The ratio barely changes (rounding to whole grey levels moves it a little).
    assert sharpness(dim, [0, 0, 200, 200]) == pytest.approx(sharpness(sharp, [0, 0, 200, 200]), rel=0.25)
    assert quality_problem(dim, [face()]) is None


def test_flat_crop_has_no_detail():
    assert sharpness(np.full((100, 100, 3), 120, np.uint8), [0, 0, 100, 100]) == 0.0


def test_box_outside_the_image_is_safe():
    assert face_brightness(checkerboard(), [500, 500, 600, 600]) == 0.0


# --- quality checks ---------------------------------------------------------------------------


@pytest.mark.parametrize(("faces", "problem"), [
    ([], "no_face"),
    ([face(), face()], "multiple_faces"),
    ([face(x2=100)], "too_small"),  # 90 px wide
    ([face(score=0.3)], "low_score"),
    ([face()], None),
])
def test_quality_checks(faces, problem):
    assert quality_problem(checkerboard(), faces) == problem


def test_blurry_face_is_refused():
    blurred = cv2.GaussianBlur(texture(), (31, 31), 10)
    assert quality_problem(blurred, [face()]) == "blurry"


# --- template and similarity ------------------------------------------------------------------


def test_template_is_normalised_mean():
    a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    template = make_template([a, b])
    assert np.linalg.norm(template) == pytest.approx(1.0)
    assert similarity(template, a) == pytest.approx(np.sqrt(0.5))
    with pytest.raises(ValueError):
        make_template([])


def test_similarity_of_unit_vectors():
    v = np.array([0.6, 0.8])
    assert similarity(v, v) == pytest.approx(1.0)
    assert similarity(v, -v) == pytest.approx(-1.0)


# --- with the real model (face experiments environment only) ----------------------------------


@pytest.mark.model
def test_real_model_end_to_end():
    pytest.importorskip("insightface")
    from insightface.data import get_image

    from app.factors.face.pipeline import FaceEmbedder

    embedder = FaceEmbedder()
    group = get_image("t1")  # InsightFace's sample photo: 6 people
    assert embedder.analyse(group).reason == "multiple_faces"

    # One person: crop a face and enlarge it 1.5x so it is wider than 112 px. (Enlarging a lot
    # makes the image soft, and the sharpness check may then refuse it as "blurry".)
    faces = sorted(embedder._model().get(group), key=lambda f: f.bbox[0])

    def crop(f):
        x1, y1, x2, y2 = f.bbox.astype(int)
        pad = (x2 - x1) // 2
        part = group[max(0, y1 - pad):y2 + pad, max(0, x1 - pad):x2 + pad]
        return cv2.resize(part, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)

    person, other = crop(faces[0]), crop(faces[1])

    enrolled, mirrored, stranger = embedder.analyse_frames(
        [encode_frame(person), encode_frame(cv2.flip(person, 1)), encode_frame(other)])
    assert enrolled.usable and enrolled.embedding.shape == (512,)
    template = make_template([enrolled.embedding])
    assert similarity(template, mirrored.embedding) > 0.6  # same face
    if stranger.usable:
        assert similarity(template, stranger.embedding) < 0.3  # different person

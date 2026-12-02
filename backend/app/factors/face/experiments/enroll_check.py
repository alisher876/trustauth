"""Week 5: run the REAL enrollment rules on your webcam and print the numbers needed to tune them.

For every frame: usable or why not, face width, detector score, sharpness, brightness. Then the enrollment
outcome (enrollment.build_template) and how similar each frame is to the others. Use it to tune:

    pipeline.MIN_SHARPNESS      0.01  sharp webcam faces should be well above it, shaken/blurred ones below
    pipeline.DIM_BRIGHTNESS     70    normal room light above, dim light below (calibrate with a lux meter later)
    enrollment.MIN_CONSISTENCY  0.4   your own frames above it, a second person's frames below it

Run from the repository root, in the face environment (experiments/requirements.txt):

    python backend/app/factors/face/experiments/enroll_check.py                 # webcam, 8 frames at 3 fps
    python backend/app/factors/face/experiments/enroll_check.py --rounds 3      # 3 enrollments in a row
    python backend/app/factors/face/experiments/enroll_check.py --images a.jpg b.jpg ...

Nothing is saved: frames, embeddings and templates stay in memory.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from statistics import median

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # the backend folder, so "app" can be imported

from app.factors.face.enrollment import ENROLL_FRAMES, MIN_CONSISTENCY, build_template  # noqa: E402
from app.factors.face.factor import ENROLL_FPS  # noqa: E402
from app.factors.face.pipeline import (  # noqa: E402
    DIM_BRIGHTNESS,
    MIN_SHARPNESS,
    FaceEmbedder,
    FrameResult,
    decode_frame,
    encode_frame,
    face_brightness,
    quality_problem,
    sharpness,
    similarity,
)


def camera_frames(count: int, fps: int, camera: int) -> list[str]:
    """Grab `count` frames at about `fps` per second, as 640x480 JPEG data URLs (like the browser)."""
    capture = cv2.VideoCapture(camera)
    if not capture.isOpened():
        sys.exit("Cannot open the camera")
    frames = []
    try:
        while len(frames) < count:
            ok, image = capture.read()
            if not ok:
                sys.exit("Camera stopped")
            frames.append(encode_frame(cv2.resize(image, (640, 480))))
            time.sleep(1 / fps)
    finally:
        capture.release()
    return frames


def analyse_with_details(embedder: FaceEmbedder, data_url: str) -> tuple[FrameResult, str]:
    """Same result as FaceEmbedder.analyse(), plus a line with the measurements behind it."""
    image = decode_frame(data_url)
    faces = embedder._model().get(image)
    problem = quality_problem(image, faces)
    if not faces:
        return FrameResult(None, problem), "no face"
    face = faces[0]
    width = face.bbox[2] - face.bbox[0]
    details = (f"{len(faces)} face(s), width {width:.0f} px, det {face.det_score:.2f}, "
               f"sharpness {sharpness(image, face.bbox):.3f}, brightness {face_brightness(image, face.bbox):.0f}")
    if problem is not None:
        return FrameResult(None, problem), details
    result = FrameResult(face.normed_embedding, None, face_brightness(image, face.bbox), float(face.det_score))
    return result, details


def one_round(embedder: FaceEmbedder, frames: list[str]) -> None:
    started = time.perf_counter()
    results = []
    for i, data_url in enumerate(frames, 1):
        result, details = analyse_with_details(embedder, data_url)
        results.append(result)
        print(f"  frame {i}: {'ok' if result.usable else result.reason:14s} {details}")
    seconds = time.perf_counter() - started

    good = [r for r in results if r.usable]
    for i, r in enumerate(good, 1):
        others = [similarity(r.embedding, o.embedding) for o in good if o is not r]
        if others:
            print(f"  usable frame {i}: median similarity to the others {median(others):.3f}")

    outcome = build_template(results)
    verdict = "ENROLLED" if outcome.ok else f"REFUSED ({outcome.reason})"
    print(f"  -> {verdict}: {outcome.n_used} frames used, problems {outcome.problems or 'none'}, "
          f"median brightness {outcome.brightness if outcome.brightness is None else round(outcome.brightness)}")
    print(f"  -> analysis took {seconds:.1f} s for {len(frames)} frames ({seconds / len(frames) * 1000:.0f} ms/frame)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--images", type=Path, nargs="+", help="use photos instead of the webcam")
    parser.add_argument("--frames", type=int, default=ENROLL_FRAMES)
    parser.add_argument("--fps", type=int, default=ENROLL_FPS)
    parser.add_argument("--rounds", type=int, default=1, help="webcam enrollments in a row (change the light between)")
    parser.add_argument("--camera", type=int, default=0)
    args = parser.parse_args()

    print(f"limits: sharpness >= {MIN_SHARPNESS}, brightness >= {DIM_BRIGHTNESS:.0f} = normal, "
          f"consistency >= {MIN_CONSISTENCY}\n")
    embedder = FaceEmbedder()
    started = time.perf_counter()
    embedder._model()
    print(f"model loaded in {time.perf_counter() - started:.1f} s\n")

    if args.images:
        images = [cv2.imread(str(p)) for p in args.images]
        if any(image is None for image in images):
            sys.exit("Cannot read one of the images")
        one_round(embedder, [encode_frame(image) for image in images])
        return

    for round_number in range(1, args.rounds + 1):
        input(f"Round {round_number}: look at the camera, turn your head slightly, press Enter...")
        one_round(embedder, camera_frames(args.frames, args.fps, args.camera))
        print()


if __name__ == "__main__":
    main()

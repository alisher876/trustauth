"""Week 4 end-to-end check: camera frame -> browser-style JPEG data URL -> face embedding.

Uses the same code the backend will use (app/factors/face/pipeline.py), so this shows the real path
a frame takes. It "enrolls" a template from the first batch of frames, then "verifies" a second
batch against it and reports the similarity and the time per frame (target: face check <= 3 s).

Run from the repository root, in the face environment (experiments/requirements.txt):

    python backend/app/factors/face/experiments/frame_to_embedding.py                     # webcam
    python backend/app/factors/face/experiments/frame_to_embedding.py --images a.jpg b.jpg c.jpg   # photos

With --images, the first image is enrolled and every other image is verified against it.
Nothing is saved: frames and embeddings stay in memory.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # the backend folder, so "app" can be imported

from app.factors.face.pipeline import (  # noqa: E402
    DIM_BRIGHTNESS,
    FaceEmbedder,
    decode_frame,
    encode_frame,
    light_label,
    make_template,
    similarity,
)

DEMO_THRESHOLD = 0.35  # starting value; the real threshold comes from LFW in week 6


def camera_frames(count: int, fps: int, camera: int) -> list[str]:
    """Grab `count` frames at about `fps` per second, as 640x480 JPEG data URLs (like the browser)."""
    capture = cv2.VideoCapture(camera)
    if not capture.isOpened():
        sys.exit("Cannot open the camera")
    frames = []
    try:
        while len(frames) < count:
            ok, frame = capture.read()
            if not ok:
                sys.exit("Camera stopped")
            frames.append(encode_frame(cv2.resize(frame, (640, 480))))
            time.sleep(1 / fps)
    finally:
        capture.release()
    return frames


def report(name: str, results, template=None) -> None:
    for i, result in enumerate(results):
        if not result.usable:
            print(f"  {name} frame {i + 1}: not usable ({result.reason})")
            continue
        line = (f"  {name} frame {i + 1}: ok, det_score {result.det_score:.2f}, "
                f"brightness {result.brightness:.0f} ({light_label(result.brightness)})")
        if template is not None:
            score = similarity(template, result.embedding)
            line += f", similarity {score:.3f} -> {'match' if score >= DEMO_THRESHOLD else 'no match'}"
        print(line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--images", type=Path, nargs="+", help="use photos instead of the webcam")
    parser.add_argument("--frames", type=int, default=10, help="frames per batch from the webcam (default 10)")
    parser.add_argument("--fps", type=int, default=5)
    parser.add_argument("--camera", type=int, default=0)
    args = parser.parse_args()

    embedder = FaceEmbedder()
    started = time.perf_counter()
    embedder._model()  # load once, so the timings below are per frame only
    print(f"model loaded in {time.perf_counter() - started:.1f} s (once per server start)\n")

    if args.images:
        images = [cv2.imread(str(p)) for p in args.images]
        if any(image is None for image in images):
            sys.exit("Cannot read one of the images")
        enroll_frames = [encode_frame(images[0])]
        verify_frames = [encode_frame(image) for image in images[1:]]
    else:
        input("Look at the camera and press Enter to ENROLL (turn your head slightly)...")
        enroll_frames = camera_frames(args.frames, args.fps, args.camera)
        input("Now press Enter to VERIFY (or let someone else sit in front of the camera)...")
        verify_frames = camera_frames(args.frames, args.fps, args.camera)

    size_kb = sum(len(f) for f in enroll_frames + verify_frames) / 1024 / len(enroll_frames + verify_frames)
    print(f"average frame size as sent by the browser: {size_kb:.0f} KB\n")

    # The first runs of the detector AND the recognition model are slow (warm-up). A frame with a face
    # warms up both; a server does this once at start, so it is left out of the timing below.
    for _ in range(2):
        embedder.analyse(decode_frame(enroll_frames[0]))

    started = time.perf_counter()
    enrolled = embedder.analyse_frames(enroll_frames)
    good = [r.embedding for r in enrolled if r.usable]
    print(f"ENROLL: {len(good)}/{len(enrolled)} usable frames")
    report("enroll", enrolled)
    if not good:
        sys.exit("No usable frame: check light, distance (face at least 112 px wide) and that only one face is visible")
    template = make_template(good)

    t0 = time.perf_counter()
    verified = embedder.analyse_frames(verify_frames)
    per_frame = (time.perf_counter() - t0) / max(len(verify_frames), 1)
    print(f"\nVERIFY against the template (threshold {DEMO_THRESHOLD}):")
    report("verify", verified, template)
    print(f"\ntime per frame: {per_frame * 1000:.0f} ms  ->  15 frames: {per_frame * 15:.1f} s, "
          f"every 3rd of 15 frames: {per_frame * 5:.1f} s (DESIGN.md §3 target <= 3 s)")
    print(f"dim-light limit: brightness < {DIM_BRIGHTNESS:.0f}")


if __name__ == "__main__":
    main()

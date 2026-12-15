"""Face verification rules (face/DESIGN.md §3), week 6: analysed login frames + template -> decision.

Pure functions (no model, no database), so every rule is unit-tested.

    18 frames from the browser (6 fps, 3 s)
      -> only EMBED_FRAMES of them, evenly spread, go through the face model (speed, see below)
      -> usable frames (one face, big enough, sharp: the same checks as enrollment)
      -> score = MEDIAN cosine similarity to the template, clipped to 0..1 (interface §5)
      -> accepted = score >= FACE_THRESHOLD AND a blink was seen in ALL frames (liveness.py, week 7)

Why only a few frames: one frame takes about 1-3 s on a laptop CPU (week 4 finding 1), and the target
is <= 3 s for the whole face check (CLAUDE.md §9). Week 7's blink check runs the fast MediaPipe model
on all 15 frames; ArcFace only needs a few good ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

import numpy as np

from app.factors.face.pipeline import FrameResult, light_label, similarity

# Week 7: 18 frames at 6 fps (3 s) instead of 15 at 5: a blink lasts only 0.1-0.4 s, so frames 1/6 s apart
# catch the closed eye more reliably. 18 JPEGs (~1.4 MB as data URLs) stay under the 2 MB request limit.
VERIFY_FRAMES = 18  # frames the browser sends (interface §6.1, §10 #32)
VERIFY_FPS = 6
MAX_VERIFY_FRAMES = 20  # refuse bigger requests
EMBED_FRAMES = 3  # frames analysed by ArcFace; measure on the demo laptop and adjust

# Accept when the similarity is at least this. Starting value 0.35 from the demo (DESIGN.md §3).
# WEEK 6 TASK: replace it with the LFW threshold at FAR 0.1 % from M1's face_baseline.py, and write
# the run (date, number of pairs, EER, FRR there) in experiments/README.md.
FACE_THRESHOLD = 0.35


@dataclass
class VerifyOutcome:
    score: float  # 0..1, higher = more like the enrolled user (0 when no face was usable)
    accepted: bool
    light: str | None  # "normal" / "dim" from the usable frames' median brightness; None without a face
    n_used: int  # usable frames behind the score
    reason: str | None = None  # "no_face" when no analysed frame had a usable face


def pick_frames(n_frames: int, n_pick: int = EMBED_FRAMES) -> list[int]:
    """Indexes of n_pick frames spread evenly over the capture (first, middle, last for 3 of 15).

    Spread out, so one moment of blur or a blink does not spoil every analysed frame.
    """
    if n_frames <= 0:
        return []
    if n_pick >= n_frames:
        return list(range(n_frames))
    if n_pick == 1:
        return [n_frames // 2]
    return sorted({round(i * (n_frames - 1) / (n_pick - 1)) for i in range(n_pick)})


def choose_template(templates: dict[str, np.ndarray], device_type: str) -> tuple[str, np.ndarray] | None:
    """The template enrolled on the same kind of device if there is one, otherwise any other (DESIGN.md §2)."""
    if not templates:
        return None
    if device_type in templates:
        return device_type, templates[device_type]
    other = sorted(templates)[0]  # "laptop" before "phone": the same answer every time
    return other, templates[other]


def decide(results: list[FrameResult], template: np.ndarray, threshold: float = FACE_THRESHOLD) -> VerifyOutcome:
    """Score and decision from the analysed frames (see the module docstring)."""
    usable = [r for r in results if r.usable]
    if not usable:
        return VerifyOutcome(0.0, False, None, 0, "no_face")
    score = float(np.clip(median(similarity(r.embedding, template) for r in usable), 0.0, 1.0))
    light = light_label(median(r.brightness for r in usable))
    return VerifyOutcome(round(score, 4), score >= threshold, light, len(usable))

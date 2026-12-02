"""Face enrollment rules (face/DESIGN.md §2), week 5: analysed frames -> template, or a reason to retry.

Pure functions on the pipeline's FrameResults (no model, no database), so every rule is unit-tested.

    8 frames ... pipeline (decode, detect, quality checks, embedding) ... FrameResults
        1. keep the usable frames                        fewer than 5 -> "too_few_good_frames"
        2. light: median brightness of the kept frames   dim          -> "too_dark"
        3. consistency: drop a frame whose MEDIAN similarity to the other kept frames is low (someone
           walked into view, a bad detection); fewer than 5 left       -> "too_few_good_frames"
           Comparing with the other frames, not with their mean, also catches a 50/50 mix of two
           people: against the mean of both, every frame would still look similar (~0.7).
        4. template = mean of the kept embeddings, normalised to length 1 (pipeline.make_template)
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from statistics import median

import numpy as np

from app.factors.face.pipeline import FrameResult, light_label, make_template, similarity

ENROLL_FRAMES = 8  # frames the browser sends (DESIGN.md said 10; 8 because one frame takes ~1-3 s on CPU, week 4)
MAX_ENROLL_FRAMES = 12  # refuse bigger requests (each frame costs seconds of CPU)
MIN_GOOD_FRAMES = 5  # DESIGN.md §2
# A frame is dropped when its median similarity to the other frames is below this. Two frames of the
# same person are usually 0.6-0.9 apart, two different people 0-0.3 (week 4 results). Tune on webcams.
MIN_CONSISTENCY = 0.4


@dataclass
class EnrollmentOutcome:
    """Template (None if refused), the reason if refused, and counts to tell the user what went wrong."""

    template: np.ndarray | None
    reason: str | None  # None, "too_few_good_frames", "too_dark"
    n_used: int = 0
    brightness: float | None = None
    problems: dict[str, int] = field(default_factory=dict)  # e.g. {"no_face": 2, "blurry": 1, "inconsistent": 1}

    @property
    def ok(self) -> bool:
        return self.template is not None


def build_template(results: list[FrameResult]) -> EnrollmentOutcome:
    """Apply the enrollment rules to the analysed frames (see the module docstring)."""
    problems = Counter(r.reason for r in results if not r.usable)
    good = [r for r in results if r.usable]
    if len(good) < MIN_GOOD_FRAMES:
        return EnrollmentOutcome(None, "too_few_good_frames", len(good), problems=dict(problems))

    # The template should be the best possible reference, so enrollment needs normal light (DESIGN.md §2).
    brightness = median(r.brightness for r in good)
    if light_label(brightness) == "dim":
        return EnrollmentOutcome(None, "too_dark", len(good), brightness, dict(problems))

    consistent = [r for i, r in enumerate(good)
                  if median(similarity(r.embedding, other.embedding) for j, other in enumerate(good) if j != i)
                  >= MIN_CONSISTENCY]
    if len(consistent) < len(good):
        problems["inconsistent"] += len(good) - len(consistent)
    if len(consistent) < MIN_GOOD_FRAMES:
        return EnrollmentOutcome(None, "too_few_good_frames", len(consistent), brightness, dict(problems))

    template = make_template([r.embedding for r in consistent])
    return EnrollmentOutcome(template, None, len(consistent), brightness, dict(problems))

"""Real face factor. Week 5: enrollment. Week 6: verification (+ threshold from LFW). Week 7: blink liveness.

Implements the Factor interface (docs/interface.md §4) as designed in face/DESIGN.md.

Enrollment, in short:
  enroll_start   tell the browser how to capture: 8 frames at 3 fps, normal light, turn the head slightly
  enroll_finish  frames -> pipeline (in a worker thread) -> enrollment rules -> template saved per device type

Verification (verification.py + liveness.py):
  start          tell the browser: 18 frames at 6 fps, blink once
  verify         3 of the frames -> pipeline -> median similarity to the template -> score >= threshold
                 all frames -> MediaPipe eye landmarks -> blink seen?        (week 7, liveness.py)
                 accepted = similarity passes AND blink seen. A printed photo matches the face but cannot
                 blink: it is rejected, and `score` still shows the similarity (face/DESIGN.md §3.5).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading

import numpy as np

from app.factors.base import EnrollResult, FactorResult, LoginContext
from app.factors.face.enrollment import ENROLL_FRAMES, MAX_ENROLL_FRAMES, MIN_GOOD_FRAMES, build_template
from app.factors.face.liveness import BlinkDetector, LivenessUnavailable
from app.factors.face.pipeline import FaceEmbedder, FrameError, FrameResult
from app.factors.face.storage import FaceStore, SqlFaceStore
from app.factors.face.verification import (
    MAX_VERIFY_FRAMES,
    VERIFY_FPS,
    VERIFY_FRAMES,
    choose_template,
    decide,
    pick_frames,
)

logger = logging.getLogger(__name__)

ENROLL_FPS = 3


def blink_required() -> bool:
    """FACE_REQUIRE_BLINK (default true). false = similarity only, e.g. for the Trust Lab's score-only runs."""
    return os.getenv("FACE_REQUIRE_BLINK", "true").strip().lower() != "false"


class FaceFactor:
    name = "face"

    def __init__(self, store: FaceStore | None = None, embedder: FaceEmbedder | None = None,
                 liveness: BlinkDetector | None = None) -> None:
        self.store = store or SqlFaceStore()
        self.embedder = embedder or FaceEmbedder()
        self.liveness = liveness or BlinkDetector()
        # One model, used by one request at a time: InsightFace uses all CPU cores for one frame anyway,
        # and the lock stops two first requests from loading the model twice.
        self._lock = threading.Lock()

    async def is_enrolled(self, user_id: str) -> bool:
        return bool(self.store.templates(user_id))

    def is_available(self, ctx: LoginContext) -> bool:
        return ctx.has_camera

    def warm_up(self) -> None:
        """Load the model and run it once, so the first login is not slow (week 4 finding 2).

        Called by the backend at start, in a background thread. Without InsightFace it does nothing.
        """
        try:
            with self._lock:
                self.embedder._model().get(np.zeros((480, 640, 3), dtype=np.uint8))
            logger.info("face model loaded and warmed up")
        except ImportError:
            logger.warning("InsightFace is not installed in the backend: the face factor cannot run")
        if blink_required():
            try:
                self.liveness.warm_up()
                logger.info("blink (liveness) model loaded")
            except LivenessUnavailable as error:
                logger.warning("blink check cannot run (%s): face logins will be unavailable", error)

    # --- verification (week 6) ------------------------------------------------------------------

    async def start(self, user_id: str, ctx: LoginContext) -> dict:
        # interface §6.1; blink_required becomes true with the liveness check (week 7)
        return {"frames_needed": VERIFY_FRAMES, "fps": VERIFY_FPS, "blink_required": blink_required(), "timeout_s": 10}

    async def verify(self, user_id: str, payload: dict, ctx: LoginContext) -> FactorResult:
        """Payload {"frames": [...], "fps": 5} or {"client_error": "NotAllowedError"} (camera refused)."""
        if not isinstance(payload, dict):
            return self._result(False, error="bad_payload")
        if "client_error" in payload:
            # Camera permission denied, no camera, "I can't use face right now": the factor cannot run here.
            return self._result(False, error="unavailable", reason="camera")
        frames = payload.get("frames")
        if (not isinstance(frames, list) or not 1 <= len(frames) <= MAX_VERIFY_FRAMES
                or not all(isinstance(f, str) for f in frames)):
            return self._result(False, error="bad_payload")

        chosen = choose_template(self.store.templates(user_id), ctx.device_type)
        if chosen is None:
            return self._result(False, error="not_enrolled")
        template_device, template = chosen

        try:
            picked = [frames[i] for i in pick_frames(len(frames))]
            results = await asyncio.to_thread(self._analyse, picked)
            # Blink check on ALL frames (fast model), only when a blink is required.
            liveness = await asyncio.to_thread(self.liveness.check_frames, frames) if blink_required() else None
        except FrameError:
            return self._result(False, error="bad_payload")
        except ImportError:
            logger.error("InsightFace is not installed in the backend; face verification is off")
            return self._result(False, error="unavailable", reason="model_unavailable")
        except LivenessUnavailable as error:
            logger.error("blink check cannot run (%s); face verification is off", error)
            return self._result(False, error="unavailable", reason="model_unavailable")

        outcome = decide(results, template)
        if outcome.reason == "no_face":
            # interface §5 change 9: no usable face = unavailable + reason, so it counts against availability
            return self._result(False, error="unavailable", reason="no_face")
        context = {"light": outcome.light, "template": template_device}
        accepted = outcome.accepted
        if liveness is not None:
            # The Trust Lab separates "face did not match" from "matched but no blink" (printed photo attack).
            context.update(liveness_passed=liveness.passed, blinks=liveness.blinks,
                           ear_open=liveness.open_ear, ear_min=liveness.min_ear)
            accepted = accepted and liveness.passed
        return FactorResult(factor=self.name, accepted=accepted, score=outcome.score, duration_ms=0,
                            context=context)

    def _result(self, accepted: bool, error: str | None = None, reason: str | None = None) -> FactorResult:
        # duration_ms = 0: the core measures the time from challenge to answer (interface §5).
        return FactorResult(factor=self.name, accepted=accepted, score=0.0, duration_ms=0,
                            context={"reason": reason} if reason else {}, error=error)

    # --- enrollment (week 5) ---------------------------------------------------------------------

    async def enroll_start(self, user_id: str, ctx: LoginContext) -> dict:
        return {
            "frames_needed": ENROLL_FRAMES,
            "fps": ENROLL_FPS,
            "timeout_s": 20,
            "device_type": ctx.device_type,  # the template is saved for this kind of device
            "instructions": "Use normal light. Look at the camera and turn your head slightly left and right.",
        }

    async def enroll_finish(self, user_id: str, payload: dict, ctx: LoginContext) -> EnrollResult:
        """Payload {"frames": ["data:image/jpeg;base64,...", ...]}. Reasons: see the table in UPLOAD.md."""
        frames = payload.get("frames") if isinstance(payload, dict) else None
        if (not isinstance(frames, list) or not MIN_GOOD_FRAMES <= len(frames) <= MAX_ENROLL_FRAMES
                or not all(isinstance(f, str) for f in frames)):
            return EnrollResult(done=False, reason="bad_payload")

        try:
            # The model takes seconds per frame. Running it in a worker thread keeps the server
            # answering other requests (other logins, /health) meanwhile.
            results = await asyncio.to_thread(self._analyse, frames)
        except FrameError:
            return EnrollResult(done=False, reason="bad_payload")
        except ImportError:
            logger.error("InsightFace is not installed in the backend; face enrollment is off")
            return EnrollResult(done=False, reason="model_unavailable")

        outcome = build_template(results)
        logger.info("face enrollment %s on %s: used %d frames, problems %s, reason %s",
                    user_id, ctx.device_type, outcome.n_used, outcome.problems, outcome.reason)
        if not outcome.ok:
            return EnrollResult(done=False, reason=outcome.reason)
        self.store.save(user_id, ctx.device_type, outcome.template, outcome.n_used)
        return EnrollResult(done=True, remaining=0)

    def _analyse(self, frames: list[str]) -> list[FrameResult]:
        with self._lock:
            return self.embedder.analyse_frames(frames)

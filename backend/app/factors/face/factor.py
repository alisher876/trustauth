"""Real face factor. Week 5: enrollment. Week 6: verification (+ threshold from LFW), week 7: blink liveness.

Implements the Factor interface (docs/interface.md §4) as designed in face/DESIGN.md. Until verification
is finished, is_available() returns False, so the engine never selects the real face factor at login,
but users can already enroll.

Enrollment, in short:
  enroll_start   tell the browser how to capture: 8 frames at 3 fps, normal light, turn the head slightly
  enroll_finish  frames -> pipeline (in a worker thread) -> enrollment rules -> template saved per device type
"""

from __future__ import annotations

import asyncio
import logging
import threading

from app.factors.base import EnrollResult, FactorResult, LoginContext
from app.factors.face.enrollment import ENROLL_FRAMES, MAX_ENROLL_FRAMES, MIN_GOOD_FRAMES, build_template
from app.factors.face.pipeline import FaceEmbedder, FrameError, FrameResult
from app.factors.face.storage import FaceStore, SqlFaceStore

logger = logging.getLogger(__name__)

VERIFY_READY = False  # week 6: set to True when verify() is implemented
ENROLL_FPS = 3


class FaceFactor:
    name = "face"

    def __init__(self, store: FaceStore | None = None, embedder: FaceEmbedder | None = None) -> None:
        self.store = store or SqlFaceStore()
        self.embedder = embedder or FaceEmbedder()
        # One model, used by one request at a time: InsightFace uses all CPU cores for one frame anyway,
        # and the lock stops two first requests from loading the model twice.
        self._lock = threading.Lock()

    async def is_enrolled(self, user_id: str) -> bool:
        return bool(self.store.templates(user_id))

    def is_available(self, ctx: LoginContext) -> bool:
        # Week 6: `return ctx.has_camera`. Until then the real face factor is never selected at login.
        return VERIFY_READY and ctx.has_camera

    async def start(self, user_id: str, ctx: LoginContext) -> dict:
        return {"frames_needed": 15, "fps": 5, "blink_required": True, "timeout_s": 10}  # interface §6.1

    async def verify(self, user_id: str, payload: dict, ctx: LoginContext) -> FactorResult:
        # Week 6. Never selected before then (is_available).
        return FactorResult(factor=self.name, accepted=False, score=0.0, duration_ms=0, error="unavailable")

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

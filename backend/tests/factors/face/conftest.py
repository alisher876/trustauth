"""Face tests: the "frames" are tokens like "alice" (see FakeEmbedder), not images, so the real MediaPipe
blink check is replaced by FakeBlink for every face test. A frame token "photo" means "no blink seen"
(a printed photo). The real blink rules are tested in test_liveness.py without the model.
"""

import pytest

from app.factors.face import factor as face_factor
from app.factors.face.liveness import LivenessOutcome


class FakeBlink:
    def __init__(self) -> None:
        self.calls = 0

    def check_frames(self, frames):
        self.calls += 1
        blinked = "photo" not in frames
        return LivenessOutcome(blinked, 1 if blinked else 0, len(frames), 0.3, 0.12 if blinked else 0.3)

    def warm_up(self):
        pass


@pytest.fixture(autouse=True)
def fake_blink(monkeypatch):
    monkeypatch.setattr(face_factor, "BlinkDetector", FakeBlink)
    monkeypatch.delenv("FACE_REQUIRE_BLINK", raising=False)

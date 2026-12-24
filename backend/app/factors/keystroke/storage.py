"""Where keystroke samples are kept (keystroke/DESIGN.md §3).

Table `keystroke_profiles`: per user, the timing vectors of their enrollment typings (JSON list of lists of
seconds). Never the characters: the browser sends opaque key labels and features.py keeps timings only.
The fitted model (mean, deviation, d_ref) is NOT stored: refitting 10 samples takes well under a
millisecond, so there is one source of truth and nothing to keep in sync.

This is behavioural biometric data (CLAUDE.md §13): pseudonymised user IDs, local database only, deleted
after the project, never in git.

Two stores with the same methods:
- SqlKeystrokeStore      PostgreSQL (SQLite in the dev server), used by the running platform
- InMemoryKeystrokeStore a dict, used in unit tests
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Protocol

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import SessionLocal
from app.core.models import Base, utc_now


class KeystrokeProfile(Base):
    __tablename__ = "keystroke_profiles"

    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    n_keys: Mapped[int] = mapped_column(Integer)  # keystrokes per typing; every sample has 3*n_keys - 2 features
    samples: Mapped[str] = mapped_column(Text)  # JSON: [[0.095, 0.180, ...], ...] seconds
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class KeystrokeStore(Protocol):
    def get_samples(self, user_id: str) -> list[list[float]]: ...

    def add_sample(self, user_id: str, sample: list[float]) -> int: ...

    def clear(self, user_id: str) -> None: ...


def _n_keys(sample: list[float]) -> int:
    return (len(sample) + 2) // 3


class SqlKeystrokeStore:
    def __init__(self, session_factory=SessionLocal) -> None:
        self.session_factory = session_factory

    def get_samples(self, user_id: str) -> list[list[float]]:
        with self.session_factory() as db:
            row = db.get(KeystrokeProfile, user_id)
            return json.loads(row.samples) if row else []

    def add_sample(self, user_id: str, sample: list[float]) -> int:
        """Append one typing; return how many the user now has."""
        with self.session_factory() as db:
            row = db.get(KeystrokeProfile, user_id)
            if row is None:
                row = KeystrokeProfile(user_id=user_id, n_keys=_n_keys(sample), samples="[]")
                db.add(row)
            samples = json.loads(row.samples) + [sample]
            row.samples = json.dumps(samples)
            row.updated_at = utc_now()
            db.commit()
            return len(samples)

    def clear(self, user_id: str) -> None:
        with self.session_factory() as db:
            row = db.get(KeystrokeProfile, user_id)
            if row is not None:
                db.delete(row)
                db.commit()


class InMemoryKeystrokeStore:
    def __init__(self) -> None:
        self.samples: dict[str, list[list[float]]] = {}

    def get_samples(self, user_id: str) -> list[list[float]]:
        return [list(s) for s in self.samples.get(user_id, [])]

    def add_sample(self, user_id: str, sample: list[float]) -> int:
        self.samples.setdefault(user_id, []).append(list(sample))
        return len(self.samples[user_id])

    def clear(self, user_id: str) -> None:
        self.samples.pop(user_id, None)

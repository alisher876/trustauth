"""Where face templates are kept (face/DESIGN.md §2.4).

Table `face_templates`: one template per user AND device type ("laptop" / "phone"). Week 5 decision on
DESIGN.md §2.5: laptop and phone cameras differ a lot, so a user may enroll on both, and verification
(week 6) can compare with the template made on the same kind of device. Enrolling again on the same
device type replaces that template.

A template is 512 float32 numbers (2 KB), stored as raw bytes. Frames are NEVER stored. Templates are
biometric data: only for consenting volunteers, deleted at the end of the project (DESIGN.md §6).

Two stores with the same methods:
- SqlFaceStore       PostgreSQL, used by the running platform
- InMemoryFaceStore  a dict, used in unit tests
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

import numpy as np
from sqlalchemy import DateTime, Integer, LargeBinary, String, select
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import SessionLocal
from app.core.models import Base, utc_now

EMBEDDING_SIZE = 512


def to_bytes(template: np.ndarray) -> bytes:
    vector = np.asarray(template, dtype=np.float32)
    if vector.shape != (EMBEDDING_SIZE,):
        raise ValueError(f"template must have {EMBEDDING_SIZE} numbers, got shape {vector.shape}")
    return vector.tobytes()


def from_bytes(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype=np.float32).copy()


class FaceTemplate(Base):
    __tablename__ = "face_templates"

    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    device_type: Mapped[str] = mapped_column(String(10), primary_key=True)  # "laptop" | "phone"
    embedding: Mapped[bytes] = mapped_column(LargeBinary)
    n_frames: Mapped[int] = mapped_column(Integer)  # frames the template was averaged from
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FaceStore(Protocol):
    def templates(self, user_id: str) -> dict[str, np.ndarray]: ...

    def save(self, user_id: str, device_type: str, template: np.ndarray, n_frames: int) -> None: ...


class SqlFaceStore:
    def __init__(self, session_factory=SessionLocal) -> None:
        self.session_factory = session_factory

    def templates(self, user_id: str) -> dict[str, np.ndarray]:
        with self.session_factory() as db:
            rows = db.scalars(select(FaceTemplate).where(FaceTemplate.user_id == user_id))
            return {row.device_type: from_bytes(row.embedding) for row in rows}

    def save(self, user_id: str, device_type: str, template: np.ndarray, n_frames: int) -> None:
        with self.session_factory() as db:
            row = db.get(FaceTemplate, (user_id, device_type))
            if row is None:
                db.add(FaceTemplate(user_id=user_id, device_type=device_type, embedding=to_bytes(template),
                                    n_frames=n_frames))
            else:
                row.embedding, row.n_frames, row.created_at = to_bytes(template), n_frames, utc_now()
            db.commit()


class InMemoryFaceStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[np.ndarray, int]] = {}

    def templates(self, user_id: str) -> dict[str, np.ndarray]:
        return {device: template.copy() for (uid, device), (template, _) in self.rows.items() if uid == user_id}

    def save(self, user_id: str, device_type: str, template: np.ndarray, n_frames: int) -> None:
        self.rows[(user_id, device_type)] = (from_bytes(to_bytes(template)), n_frames)  # same rounding as SQL

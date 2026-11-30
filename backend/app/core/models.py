"""Database tables (SQLAlchemy 2.0).

users     one row per account. The username only lives here; everything else uses the
          pseudonymous user_id (CLAUDE.md §13).
attempts  one row per factor attempt: the attempt log of docs/interface.md §9, which the
          Trust Lab analyses.
logins    one row per login (week 6): how it ended, the risk, the selection and its reasons, the
          environment. The admin page shows it; the attempts of a login share its login_id.
known_networks / known_devices
          where a user has logged in successfully before; used by the context collector
          (LoginContext.network / known_device).

Tables are created with `create_all` at start-up. Factor-owned tables (e.g. password
credentials) use the same `Base`, so they are created too once their factor is registered.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# JSONB on PostgreSQL (indexable, compact); plain JSON elsewhere (SQLite in tests).
JSONType = JSON().with_variant(JSONB(), "postgresql")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_user_id() -> str:
    """Random pseudonymous ID like "u_3f9a1c0b7d2e4a6f". Carries no personal information."""
    return "u_" + secrets.token_hex(8)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_user_id)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Attempt(Base):
    __tablename__ = "attempts"

    attempt_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    login_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), index=True)
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    factor: Mapped[str] = mapped_column(String(20))
    accepted: Mapped[bool] = mapped_column(Boolean)
    score: Mapped[float] = mapped_column(Float)
    duration_ms: Mapped[int] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Study labels: set from the admin dashboard during study sessions (later); null in normal use.
    is_genuine: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    attack_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    study_session_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    condition: Mapped[str] = mapped_column(String(20))
    context: Mapped[dict] = mapped_column(JSONType)
    risk_level: Mapped[str] = mapped_column(String(10))
    selected_factors: Mapped[list] = mapped_column(JSONType)
    selector: Mapped[str] = mapped_column(String(10))


class LoginRecord(Base):
    """One login from start to finish. Written by the core (app/core/login_log.py)."""

    __tablename__ = "logins"

    login_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)  # null = unknown username
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="in_progress")  # in_progress | authenticated | denied
    risk_level: Mapped[str] = mapped_column(String(10))
    risk: Mapped[dict] = mapped_column(JSONType)  # {"points": 3, "reasons": [...]}
    selector: Mapped[str] = mapped_column(String(10))
    selection: Mapped[dict] = mapped_column(JSONType)  # plan, spare, scores, ms, trust_table version
    passed: Mapped[list] = mapped_column(JSONType, default=list)
    failed: Mapped[list] = mapped_column(JSONType, default=list)
    context: Mapped[dict] = mapped_column(JSONType)  # the LoginContext (final: face may have measured the light)


class KnownNetwork(Base):
    """An IP address this user has logged in from successfully. Makes LoginContext.network "known"."""

    __tablename__ = "known_networks"
    __table_args__ = (UniqueConstraint("user_id", "ip"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    ip: Mapped[str] = mapped_column(String(45))  # 45 characters fits any IPv6 address
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class KnownDevice(Base):
    """A browser that received our device cookie after a successful login. Makes known_device true.

    Only the SHA-256 hash of the cookie is stored, so a database leak does not reveal valid cookies.
    """

    __tablename__ = "known_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(40), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

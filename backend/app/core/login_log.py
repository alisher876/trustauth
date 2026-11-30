"""The logins table (models.LoginRecord): what the admin page shows about every login.

record_start   when a login starts: who, risk, which factors were chosen and why, the environment
record_finish  when it ends: authenticated or denied, which factors passed / failed, final environment
               (the face factor may have measured the light in between)

A login that is never finished stays "in_progress"; the admin page shows it as abandoned once it has
expired in Redis (10 minutes). Unknown usernames get a row too (user_id null; the name tried is not
stored), so guessing attempts are visible.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.models import LoginRecord, utc_now
from app.factors.base import LoginContext


def record_start(db: Session, login_id: str, user_id: str | None, ctx: LoginContext, risk: dict,
                 selection: dict) -> None:
    """`selection`: selector, plan, spare, scores, k, usable, ms, trust_table (built by the caller)."""
    db.add(LoginRecord(
        login_id=login_id, user_id=user_id, risk_level=risk["level"],
        risk={"points": risk["points"], "reasons": risk["reasons"]},
        selector=selection["selector"], selection=selection, context=ctx.model_dump(),
    ))
    db.commit()


def record_finish(db: Session, login_id: str, status: str, ctx: LoginContext, passed: list[str],
                  failed: list[str]) -> None:
    row = db.get(LoginRecord, login_id)
    if row is None:  # a login started before this table existed
        return
    row.status, row.finished_at = status, utc_now()
    row.passed, row.failed, row.context = list(passed), list(failed), ctx.model_dump()
    db.commit()

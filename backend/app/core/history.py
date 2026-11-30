"""What the engine needs to know about a user's earlier logins (read from the attempt log).

recent_plans: the factor plans of the user's last logins in the same condition, newest first. The
adaptive selector's repetition penalty uses them (engine/selection.py), so a user is not asked for
the same factors again and again.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import Attempt

# Rows to read: enough for a few logins even if each had several attempts (retries, two factors).
_ROWS_TO_SCAN = 60


def recent_plans(db: Session, user_id: str, condition: str, limit: int = 5) -> list[list[str]]:
    """The `selected_factors` of the user's last `limit` logins in `condition`, newest first."""
    rows = db.execute(
        select(Attempt.login_id, Attempt.selected_factors)
        .where(Attempt.user_id == user_id, Attempt.condition == condition)
        .order_by(Attempt.timestamp.desc())
        .limit(_ROWS_TO_SCAN)
    )
    plans: list[list[str]] = []
    seen: set[str] = set()
    for login_id, selected in rows:
        if str(login_id) in seen:
            continue
        seen.add(str(login_id))
        plans.append(list(selected or []))
        if len(plans) == limit:
            break
    return plans

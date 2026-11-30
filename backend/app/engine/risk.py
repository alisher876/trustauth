"""Risk score v1 (week 5): how risky one login looks, from its LoginContext alone.

Rule-based, as planned for v1 (CLAUDE.md §7). Each warning sign adds points; the total gives the level:

    signal                                              points   why
    browser has no device cookie for this user          2        strongest sign of a different person:
      (known_device = false)                                     a stolen password is usually tried
                                                                 from the attacker's own device
    IP never used in a successful login (network)       1        weaker: phones change IP often
    night, 00:00-05:59 Tashkent time (hour)             1        few genuine logins, attacks run anytime
    1-2 failed passwords in the last 15 min             1        a typo is normal ...
    3 or more failed passwords in the last 15 min       2        ... repeated failures look like guessing

    0-1 points -> low      2-3 points -> medium      4 or more -> high

The device weighs more than the network, following risk-based authentication studies where the
device/browser and IP were the most useful signals (Wiefling et al., 2019). Examples:

    known device, known network, daytime          0  low
    known device, new network (travelling)        1  low
    new device, known network                     2  medium
    new device, new network                       3  medium
    new device, new network, at night             4  high
    known device, 3 failed passwords, at night    3  medium

Pure functions: no database, no Redis, no randomness. The caller builds the LoginContext.
v2 ideas (later): the user's own usual hours instead of a fixed night window, IP geolocation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.factors.base import LoginContext

RiskLevel = Literal["low", "medium", "high"]
RISK_LEVELS: tuple[RiskLevel, ...] = ("low", "medium", "high")

# Points per warning sign (see the table above).
NEW_DEVICE_POINTS = 2
UNKNOWN_NETWORK_POINTS = 1
NIGHT_POINTS = 1
SOME_FAILURES_POINTS = 1
MANY_FAILURES_POINTS = 2

NIGHT_HOURS = range(0, 6)  # 00:00-05:59, LoginContext.hour is already Tashkent time
MANY_FAILURES = 3  # this many failed passwords in 15 minutes counts as "many"

# Lowest number of points for each level.
MEDIUM_FROM = 2
HIGH_FROM = 4


@dataclass(frozen=True)
class RiskAssessment:
    """The result for one login. `reasons` names every sign that added points (logged for the report)."""

    level: RiskLevel
    points: int
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"level": self.level, "points": self.points, "reasons": list(self.reasons)}


def level_for(points: int) -> RiskLevel:
    """Map a point total to low / medium / high."""
    if points < 0:
        raise ValueError("points must be >= 0")
    if points >= HIGH_FROM:
        return "high"
    if points >= MEDIUM_FROM:
        return "medium"
    return "low"


def assess_risk(ctx: LoginContext) -> RiskAssessment:
    """Add up the warning signs in the context and return the level with its reasons."""
    signs: list[tuple[str, int]] = []
    if not ctx.known_device:
        signs.append(("new_device", NEW_DEVICE_POINTS))
    if ctx.network != "known":
        signs.append(("unknown_network", UNKNOWN_NETWORK_POINTS))
    if ctx.hour in NIGHT_HOURS:
        signs.append(("night", NIGHT_POINTS))
    if ctx.recent_failures >= MANY_FAILURES:
        signs.append(("many_failures", MANY_FAILURES_POINTS))
    elif ctx.recent_failures > 0:
        signs.append(("some_failures", SOME_FAILURES_POINTS))

    points = sum(value for _, value in signs)
    return RiskAssessment(level=level_for(points), points=points, reasons=tuple(name for name, _ in signs))

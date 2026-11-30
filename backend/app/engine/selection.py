"""Factor selection (CLAUDE.md §7). Week 3: fixed selector. Week 5: k from the risk level.
Week 6: selection engine v1, the ADAPTIVE selector, plus random and greedy for the comparison study.

Adaptive, in short:
    score(f) = trust(f, condition) x context_fit(f, ctx) - repetition_penalty(f, recent logins)
    pick k factors one by one, at random, with probability proportional to score ** SHARPNESS,
    and a factor whose category (know / have / are / do) is already in the plan gets its weight
    multiplied by DIVERSITY_FACTOR.

Why random and not simply "the k best": an attacker who knows the system must not be able to predict
which factors a login will ask for (unpredictability = Shannon entropy, metrics.md). SHARPNESS keeps
strong factors more likely; the repetition penalty spreads choices over time.

The four selectors (logged in the attempt log's `selector` column, compared in the study):
    fixed     always the same order (FIXED_ORDER): the baseline of week 3
    random    any usable factors, uniformly at random: unpredictable but ignores trust
    greedy    always the k highest trust x fit: strongest but fully predictable
    adaptive  the above: trust-aware AND unpredictable

Pure functions: no database, no Redis, no clock. Randomness comes from the `rng` argument, so tests
pass a seeded random.Random and the server passes random.SystemRandom (unpredictable).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from app.engine.trust_table import TrustTable
from app.factors.base import LoginContext

# Preference order for the fixed selector. Keystroke is not selected on its own: it only rides along
# with password (interface §6.3), so no selector picks it here.
FIXED_ORDER = ("password", "passkey", "face", "phone_approval")
CATEGORY = {"password": "know", "passkey": "have", "phone_approval": "have", "face": "are", "keystroke": "do"}
SELECTORS = ("adaptive", "fixed", "random", "greedy")

# How many factors to ask for at each risk level (week 5, app/engine/risk.py, decisions.md D3).
FACTORS_FOR_RISK = {"low": 1, "medium": 2, "high": 3}
DEFAULT_K = FACTORS_FOR_RISK["medium"]

# --- adaptive settings (week 6 starting values; tuned with the simulator in weeks 8-11) ---
DIM_FACE_FIT = 0.5  # face in dim light works worse (face/DESIGN.md §4); the trust table will show by how much
RECENT_LOGINS = 5  # how many of the user's recent logins (same condition) the repetition penalty looks at
REPETITION_WEIGHT = 0.15  # penalty if a factor was in ALL of them; 0 if in none
SHARPNESS = 4  # weight = score ** 4: 0.9 vs 0.6 trust -> about 5x more likely, never certain
DIVERSITY_FACTOR = 0.2  # same category as a factor already chosen -> 5x less likely
MIN_SCORE = 0.01  # a usable factor never drops to zero weight just from the penalty


@dataclass
class Selection:
    plan: list[str]  # the factors to ask for, in order
    spare: list[str]  # other usable factors, best first: replacements when one fails (core/flow.py)
    selector: str
    scores: dict[str, float] = field(default_factory=dict)  # adaptive / greedy: score of every candidate
    # Every candidate's score in parts, for the admin page and the report: trust, fit (+ why), penalty.
    details: dict[str, dict] = field(default_factory=dict)


def k_for_risk(level: str) -> int:
    """Number of factors to ask for at this risk level ("low" / "medium" / "high")."""
    try:
        return FACTORS_FOR_RISK[level]
    except KeyError:
        raise ValueError(f"unknown risk level {level!r}") from None


def candidates(usable: list[str]) -> list[str]:
    """The usable factors (enrolled AND available here) that may be selected, in FIXED_ORDER."""
    return [name for name in FIXED_ORDER if name in usable]


def select_fixed(usable: list[str], k: int = DEFAULT_K) -> list[str]:
    """Fixed selector: the first k usable factors in FIXED_ORDER (fewer if fewer are usable)."""
    if k < 1:
        raise ValueError("k must be at least 1")
    return candidates(usable)[:k]


# --- the parts of the adaptive score ----------------------------------------------------------------


def fit_reason(factor: str, ctx: LoginContext) -> str:
    """Which part of the environment set context_fit (in words, for the admin page)."""
    if factor == "face":
        if not ctx.has_camera:
            return "no camera"
        light = ctx.light or ctx.light_hint
        if light == "dim":
            return "dim light" + (" (measured by face)" if ctx.light else " (browser hint)")
        return "normal light" if light else "light unknown: assumed normal"
    if factor == "passkey" and not ctx.webauthn_supported:
        return "browser has no WebAuthn"
    return "not affected by the environment"


def score_details(usable: list[str], ctx: LoginContext, table: TrustTable,
                  recent: list[list[str]] | None = None, penalty: bool = True) -> dict[str, dict]:
    """The parts of factor_scores(): {factor: {trust, condition, fit, fit_reason, penalty, score}}."""
    recent = (recent or [])[:RECENT_LOGINS]
    details = {}
    for factor in candidates(usable):
        fit = context_fit(factor, ctx)
        pen = repetition_penalty(factor, recent) if penalty else 0.0
        trust = table.trust(factor, ctx.condition)
        details[factor] = {
            "trust": round(trust, 4), "condition": ctx.condition, "fit": fit, "fit_reason": fit_reason(factor, ctx),
            "penalty": round(pen, 4), "used_recently": sum(1 for plan in recent if factor in plan),
            "recent_logins": len(recent),
            "score": round(max(MIN_SCORE, trust * fit - pen), 4) if fit > 0 else 0.0,
        }
    return details


def context_fit(factor: str, ctx: LoginContext) -> float:
    """How well a factor suits this login's situation, 0..1 (CLAUDE.md §7).

    Hard limits (no camera, no WebAuthn, phone approval on a phone) are already handled by the factors'
    is_available(), so only soft ones remain: face in dim light still runs, but less reliably.
    """
    if factor == "face":
        if not ctx.has_camera:
            return 0.0
        return DIM_FACE_FIT if (ctx.light or ctx.light_hint) == "dim" else 1.0
    if factor == "passkey" and not ctx.webauthn_supported:
        return 0.0
    return 1.0


def repetition_penalty(factor: str, recent: list[list[str]]) -> float:
    """REPETITION_WEIGHT x (share of the recent logins that asked for this factor)."""
    if not recent:
        return 0.0
    used = sum(1 for plan in recent if factor in plan)
    return REPETITION_WEIGHT * used / len(recent)


def factor_scores(usable: list[str], ctx: LoginContext, table: TrustTable,
                  recent: list[list[str]] | None = None, penalty: bool = True) -> dict[str, float]:
    """score = trust x fit - penalty for every candidate. Fit 0 -> left out; otherwise at least MIN_SCORE."""
    recent = (recent or [])[:RECENT_LOGINS]
    scores = {}
    for factor in candidates(usable):
        fit = context_fit(factor, ctx)
        if fit <= 0:
            continue
        score = table.trust(factor, ctx.condition) * fit - (repetition_penalty(factor, recent) if penalty else 0.0)
        scores[factor] = round(max(MIN_SCORE, score), 4)
    return scores


def weighted_pick(scores: dict[str, float], k: int, rng: random.Random, sharpness: float = SHARPNESS,
                  diversity: float = DIVERSITY_FACTOR) -> list[str]:
    """Draw up to k factors without replacement, P(f) ~ score ** sharpness (x diversity if category taken)."""
    remaining = dict(scores)
    chosen: list[str] = []
    while remaining and len(chosen) < k:
        taken = {CATEGORY[c] for c in chosen}
        names = sorted(remaining)  # fixed order, so a seeded rng always gives the same result
        weights = [remaining[n] ** sharpness * (diversity if CATEGORY[n] in taken else 1.0) for n in names]
        pick = rng.choices(names, weights=weights, k=1)[0]
        chosen.append(pick)
        del remaining[pick]
    return chosen


# --- the selectors ----------------------------------------------------------------------------------


def select(selector: str, usable: list[str], ctx: LoginContext, k: int, table: TrustTable,
           recent: list[list[str]] | None = None, rng: random.Random | None = None) -> Selection:
    """Choose the factors for one login. `recent` = plans of the user's last logins in this condition."""
    if k < 1:
        raise ValueError("k must be at least 1")
    rng = rng or random.SystemRandom()

    details = score_details(usable, ctx, table, recent, penalty=(selector == "adaptive"))

    if selector == "fixed":
        plan = select_fixed(usable, k)
        return Selection(plan, [f for f in candidates(usable) if f not in plan], "fixed", details=details)

    # The other three only consider factors that can run in this context (fit > 0).
    if selector == "random":
        pool = list(factor_scores(usable, ctx, table, penalty=False))
        plan = rng.sample(pool, min(k, len(pool)))
        return Selection(plan, [f for f in pool if f not in plan], "random", details=details)

    if selector == "greedy":
        scores = factor_scores(usable, ctx, table, penalty=False)
        ranked = sorted(scores, key=lambda f: (-scores[f], FIXED_ORDER.index(f)))  # ties: fixed order
        return Selection(ranked[:k], ranked[k:], "greedy", scores, details)

    if selector == "adaptive":
        scores = factor_scores(usable, ctx, table, recent)
        plan = weighted_pick(scores, k, rng)
        spare = sorted((f for f in scores if f not in plan), key=lambda f: (-scores[f], FIXED_ORDER.index(f)))
        return Selection(plan, spare, "adaptive", scores, details)

    raise ValueError(f"unknown selector {selector!r}; must be one of {SELECTORS}")

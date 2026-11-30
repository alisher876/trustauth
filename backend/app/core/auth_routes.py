"""Registration, enrollment and the login challenge loop (docs/interface.md §7).

POST /auth/register                    create an account; returns a session for enrolling factors
POST /auth/enroll/{factor}/start       enrollment screen data (logged in)
POST /auth/enroll/{factor}/finish      submit enrollment data; may be called several times (logged in)
POST /auth/login/start                 build the context, select factors, return the first challenge
POST /auth/login/{login_id}/verify     check one factor answer; next / retry / authenticated / denied
GET  /auth/me                          who is logged in (Authorization: Bearer <session>)
GET  /auth/me/factors                  which sign-in methods the logged-in user has set up
POST /auth/logout                      end the session

Unknown usernames get a normal-looking login with decoy factors that always fail, so an
attacker cannot tell which usernames exist. Decoy attempts are not logged.
"""

from __future__ import annotations

import logging
import functools
import os
import re
import time
import uuid

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import ClientInfo, build_login_context, client_ip
from app.core.db import get_db
from app.core.flow import Decision, LoginProgress, decide
from app.core.history import recent_plans
from app.core.known import DEVICE_COOKIE, DEVICE_COOKIE_MAX_AGE_S, is_known_device, is_known_network, remember_login
from app.core.login_log import record_finish, record_start
from app.core.login_store import LoginStore, get_store
from app.core.models import Attempt, User
from app.engine.risk import assess_risk
from app.engine.selection import RECENT_LOGINS, SELECTORS, k_for_risk
from app.engine.selection import select as select_factors  # not sqlalchemy.select
from app.engine.trust_table import TrustTable, load_trust_table
from app.factors.base import FACTOR_NAMES, FactorResult, LoginContext, get_factor, registered_factors

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,32}$")
DECOY_USER = "unknown"  # user_id passed to start() for unknown usernames
# The device cookie is only sent over HTTPS when this is on (set COOKIE_SECURE=true behind HTTPS/ngrok).
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
# How many proxies stand in front of the backend (context.client_ip): 1 = Vite, 2 = ngrok + Vite.
TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "0"))


def selector_name() -> str:
    """SELECTOR environment variable: adaptive (default) / fixed / random / greedy (comparison study)."""
    name = os.getenv("SELECTOR", "adaptive").strip().lower()
    if name not in SELECTORS:
        raise ValueError(f"SELECTOR must be one of {SELECTORS}, got {name!r}")
    return name


@functools.lru_cache(maxsize=1)
def trust_table() -> TrustTable:
    """The Trust Lab's table, read once (restart the backend after M1 publishes a new one)."""
    return load_trust_table()


# --- request bodies ------------------------------------------------------------------


class RegisterRequest(BaseModel):
    username: str

    @field_validator("username")
    @classmethod
    def _valid_username(cls, value: str) -> str:
        value = value.strip().lower()
        if not USERNAME_PATTERN.fullmatch(value):
            raise ValueError("3-32 characters: lowercase letters, digits, '.', '_' or '-'")
        return value


class LoginStartRequest(BaseModel):
    username: str = Field(max_length=64)
    client: ClientInfo = ClientInfo()


class VerifyRequest(BaseModel):
    factor: str
    payload: dict = Field(default_factory=dict)


class EnrollStartRequest(BaseModel):
    client: ClientInfo = ClientInfo()


class EnrollFinishRequest(BaseModel):
    payload: dict = Field(default_factory=dict)


# --- sessions ----------------------------------------------------------------------------


def current_user_id(authorization: str = Header(default=""), store: LoginStore = Depends(get_store)) -> str:
    """Dependency: the logged-in user's id from "Authorization: Bearer <session>", else 401."""
    token = authorization.removeprefix("Bearer ").strip()
    user_id = store.session_user(token) if token else None
    if user_id is None:
        raise HTTPException(status_code=401, detail="not logged in")
    return user_id


# --- registration and enrollment ---------------------------------------------------------


@router.post("/register", status_code=201)
def register_user(body: RegisterRequest, db: Session = Depends(get_db),
                  store: LoginStore = Depends(get_store)) -> dict:
    """Create the account and log the user in, so they can enroll their first factors."""
    if db.scalar(select(User).where(User.username == body.username)) is not None:
        raise HTTPException(status_code=409, detail="username already taken")
    user = User(username=body.username)
    db.add(user)
    db.commit()
    return {"user_id": user.id, "session": store.create_session(user.id)}


def request_ip(request: Request) -> str:
    peer = request.client.host if request.client else None
    return client_ip(peer, request.headers.get("x-forwarded-for"), TRUSTED_PROXY_HOPS)


def _enroll_context(request: Request, client: ClientInfo) -> LoginContext:
    ip = request_ip(request)
    return build_login_context(f"enroll-{uuid.uuid4()}", request.headers.get("user-agent", ""), ip, client)


def _factor_or_404(name: str):
    if name not in FACTOR_NAMES or name not in registered_factors():
        raise HTTPException(status_code=404, detail=f"factor {name!r} is not available")
    return get_factor(name)


@router.post("/enroll/{factor_name}/start")
async def enroll_start(factor_name: str, body: EnrollStartRequest, request: Request,
                       user_id: str = Depends(current_user_id)) -> dict:
    factor = _factor_or_404(factor_name)
    return await factor.enroll_start(user_id, _enroll_context(request, body.client))


@router.post("/enroll/{factor_name}/finish")
async def enroll_finish(factor_name: str, body: EnrollFinishRequest, request: Request,
                        user_id: str = Depends(current_user_id)) -> dict:
    factor = _factor_or_404(factor_name)
    result = await factor.enroll_finish(user_id, body.payload, _enroll_context(request, ClientInfo()))
    return result.model_dump()


# --- login -------------------------------------------------------------------------------


@router.post("/login/start")
async def login_start(body: LoginStartRequest, request: Request, db: Session = Depends(get_db),
                      store: LoginStore = Depends(get_store),
                      device_cookie: str | None = Cookie(default=None, alias=DEVICE_COOKIE)) -> dict:
    user = db.scalar(select(User).where(User.username == body.username.strip().lower()))
    login_id = str(uuid.uuid4())
    ip = request_ip(request)
    history = {}
    if user is not None:
        history = {
            "known_network": is_known_network(db, user.id, ip),
            "known_device": is_known_device(db, user.id, device_cookie),
            "recent_failures": store.recent_failures(user.id),
        }
    ctx = build_login_context(login_id, request.headers.get("user-agent", ""), ip, body.client, **history)
    # Risk from the context only. An unknown username gets the same rules, so its decoy login
    # asks for as many factors as a real user in the same situation would.
    risk = assess_risk(ctx)

    # Usable = available in this context AND (for a real user) enrolled.
    usable = []
    for name, factor in registered_factors().items():
        if factor.is_available(ctx) and (user is None or await factor.is_enrolled(user.id)):
            usable.append(name)

    # Selection engine (week 6). The user's recent plans in this condition feed the repetition penalty;
    # an unknown username has none, like a new user.
    recent = recent_plans(db, user.id, ctx.condition, RECENT_LOGINS) if user is not None else []
    started = time.perf_counter()
    selection = select_factors(selector_name(), usable, ctx, k_for_risk(risk.level), trust_table(), recent)
    selection_ms = round((time.perf_counter() - started) * 1000, 2)  # target <= 200 ms (CLAUDE.md §9)
    plan = selection.plan
    if not plan:
        raise HTTPException(status_code=422, detail="no authentication method is usable on this device")
    progress = LoginProgress(plan=list(plan), spare=list(selection.spare))

    challenge = await get_factor(plan[0]).start(user.id if user else DECOY_USER, ctx)
    selection_info = {"selector": selection.selector, "scores": selection.scores, "ms": selection_ms,
                      "trust_table": trust_table().version}
    record_start(db, login_id, user.id if user else None, ctx, risk.to_dict(),
                 {**selection_info, "plan": list(plan), "spare": list(selection.spare), "k": k_for_risk(risk.level),
                  "usable": usable, "details": selection.details})
    store.save_login(login_id, {
        "user_id": user.id if user else None,
        "context": ctx.model_dump(),
        "selected_factors": list(plan),
        "risk": risk.to_dict(),
        "selection": selection_info,
        "progress": progress.to_dict(),
        "challenge_sent_at": time.time(),
    })
    return {"login_id": login_id, "factors": plan, "next": {"factor": plan[0], "challenge": challenge}}


@router.post("/login/{login_id}/verify")
async def login_verify(login_id: str, body: VerifyRequest, response: Response, db: Session = Depends(get_db),
                       store: LoginStore = Depends(get_store),
                       device_cookie: str | None = Cookie(default=None, alias=DEVICE_COOKIE)) -> dict:
    state = store.load_login(login_id)
    if state is None:
        raise HTTPException(status_code=404, detail="login not found or expired")
    progress = LoginProgress.from_dict(state["progress"])
    ctx = LoginContext(**state["context"])
    if body.factor != progress.current:
        raise HTTPException(status_code=409, detail=f"expected factor {progress.current!r}")

    user_id = state["user_id"]
    if user_id is None:
        # Decoy login for an unknown username: always rejected, never logged.
        result = FactorResult(factor=progress.current, accepted=False, score=0.0, duration_ms=0)
    else:
        result = await _run_verify(progress.current, user_id, body.payload, ctx)
        if result.duration_ms == 0:
            # Real factors cannot see how long the user took; the core measured challenge -> answer.
            measured = int((time.time() - state.get("challenge_sent_at", time.time())) * 1000)
            result = result.model_copy(update={"duration_ms": max(measured, 0)})
        light = result.context.get("light")
        if light in ("normal", "dim"):
            ctx.light = light  # face measured the light: the condition is now known exactly
        if result.factor == "password" and not result.accepted and result.error is None:
            ctx.recent_failures = store.add_password_failure(user_id)
        _log_attempt(db, store, login_id, user_id, result, ctx, state["selected_factors"], state.get("risk"),
                     state.get("selection"))

    decision = decide(progress, result)
    if decision.status in ("authenticated", "denied"):
        store.delete_login(login_id)
        record_finish(db, login_id, decision.status, ctx, progress.passed, progress.failed)
    else:
        state["progress"] = progress.to_dict()
        state["context"] = ctx.model_dump()
        state["challenge_sent_at"] = time.time()
        store.save_login(login_id, state)

    if decision.status == "authenticated":
        store.clear_failures(user_id)
        token = remember_login(db, user_id, ctx.ip, device_cookie)
        response.set_cookie(DEVICE_COOKIE, token, max_age=DEVICE_COOKIE_MAX_AGE_S, httponly=True,
                            samesite="lax", secure=COOKIE_SECURE)
    return await _response(decision, user_id, ctx, store)


@router.get("/me")
def me(user_id: str = Depends(current_user_id), db: Session = Depends(get_db)) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="not logged in")
    return {"user_id": user.id, "username": user.username}


@router.get("/me/factors")
async def my_factors(user_id: str = Depends(current_user_id)) -> dict:
    """For the account page: every factor the platform offers, and whether this user has set it up."""
    return {"factors": [{"factor": name, "enrolled": await factor.is_enrolled(user_id)}
                        for name, factor in registered_factors().items()]}


@router.post("/logout", status_code=204)
def logout(authorization: str = Header(default=""), store: LoginStore = Depends(get_store)) -> Response:
    """Delete the session. Always 204, so it does not reveal whether the token was valid."""
    token = authorization.removeprefix("Bearer ").strip()
    if token:
        store.delete_session(token)
    return Response(status_code=204)


# --- helpers -------------------------------------------------------------------------------


async def _run_verify(factor_name: str, user_id: str, payload: dict, ctx: LoginContext) -> FactorResult:
    """Call the factor's verify(). A crash or a result for the wrong factor becomes error "internal"."""
    try:
        result = await get_factor(factor_name).verify(user_id, payload, ctx)
        if result.factor != factor_name:
            raise ValueError(f"{factor_name} returned a result for {result.factor}")
        return result
    except Exception:
        logger.exception("factor %s failed during verify", factor_name)
        return FactorResult(factor=factor_name, accepted=False, score=0.0, duration_ms=0, error="internal")


def _log_attempt(db: Session, store: LoginStore, login_id: str, user_id: str, result: FactorResult,
                 ctx: LoginContext, selected: list[str], risk: dict | None, selection: dict | None) -> None:
    """Write one row of the attempt log (interface §9), with the current study label if one is set.

    The risk points and reasons go into `context` next to the level, so the report can show why a
    login was rated medium or high.
    """
    label = store.study_label() or {}
    risk = risk or {"level": "low", "points": 0, "reasons": []}  # a login started before week 5
    selection = selection or {"selector": "fixed"}  # a login started before week 6
    db.add(Attempt(
        login_id=login_id, user_id=user_id, factor=result.factor, accepted=result.accepted,
        score=result.score, duration_ms=result.duration_ms, error=result.error,
        is_genuine=label.get("is_genuine"), attack_type=label.get("attack_type"),
        study_session_id=label.get("study_session_id"),
        condition=ctx.condition,
        context={"login": ctx.model_dump(), "factor": result.context,
                 "risk": {"points": risk["points"], "reasons": risk["reasons"]},
                 "selection": {k: v for k, v in selection.items() if k != "selector"}},
        risk_level=risk["level"], selected_factors=selected, selector=selection["selector"],
    ))
    db.commit()


async def _response(decision: Decision, user_id: str | None, ctx: LoginContext, store: LoginStore) -> dict:
    if decision.status == "authenticated":
        return {"status": "authenticated", "session": store.create_session(user_id)}
    if decision.status == "denied":
        return {"status": "denied"}
    challenge = await get_factor(decision.factor).start(user_id or DECOY_USER, ctx)
    response = {"status": decision.status, "next": {"factor": decision.factor, "challenge": challenge}}
    if decision.status == "retry":
        response["reason"] = decision.reason
    return response

"""TrustAuth backend entry point."""

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.admin_routes import router as admin_router
from app.core.auth_routes import router as auth_router
from app.core.db import create_tables, database_is_up
from app.core.factor_setup import register_factors
from app.core.redis_store import redis_is_up
from app.factors.base import factor_mode, registered_factors


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the server starts.

    Factors are registered first: importing a real factor also defines its own tables
    (e.g. password credentials), which create_tables() then creates.
    """
    register_factors()
    create_tables()
    # Factors with a heavy model (face) load it now, in the background: the first login is then not
    # slow, and the server is already answering while the model loads (face week 4 finding 2).
    for factor in registered_factors().values():
        warm_up = getattr(factor, "warm_up", None)
        if callable(warm_up):
            threading.Thread(target=warm_up, name=f"warm-up-{factor.name}", daemon=True).start()
    yield


app = FastAPI(title="TrustAuth", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(admin_router)


@app.get("/health")
def health() -> dict:
    """Liveness check used by the frontend and by Docker.

    The API itself is "ok" if it can answer; the database and Redis are reported separately
    so a problem in one of them is visible without taking the whole API down.
    `factor_mode` tells the login page whether to show the "succeeds / fails" buttons of mock factors.
    """
    return {
        "status": "ok",
        "database": "ok" if database_is_up() else "unavailable",
        "redis": "ok" if redis_is_up() else "unavailable",
        "factor_mode": factor_mode(),
    }

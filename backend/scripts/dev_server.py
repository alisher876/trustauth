"""Run the backend WITHOUT Docker: SQLite file instead of PostgreSQL, in-memory Redis instead of Redis.

For quick demos and frontend work when Docker Desktop is not running. Not for the study: the data
lives in data/dev.sqlite3 (git-ignored) and the in-memory Redis forgets sessions on every restart.

    .venv\\Scripts\\activate
    python backend/scripts/dev_server.py          # backend on http://localhost:8000
    cd frontend && npm run dev                    # (second terminal) page on http://localhost:5173

Settings (environment variables, all optional): FACTOR_MODE (default mock), ADMIN_TOKEN (default "dev"),
TRUSTED_PROXY_HOPS (default 1: the Vite proxy), PORT (default 8000).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DATA = BACKEND.parent / "data"

# Must be set BEFORE the app is imported: app.core.db and auth_routes read them at import time.
DATA.mkdir(exist_ok=True)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(DATA / 'dev.sqlite3').as_posix()}?check_same_thread=false")
os.environ.setdefault("ADMIN_TOKEN", "dev")
os.environ.setdefault("TRUSTED_PROXY_HOPS", "1")
sys.path.insert(0, str(BACKEND))

import fakeredis  # noqa: E402
import uvicorn  # noqa: E402

from app.core import redis_store  # noqa: E402

# Swap the Redis client for an in-memory one. get_store() and /health look it up at call time.
redis_store.client = fakeredis.FakeRedis(decode_responses=True)

from app.main import app  # noqa: E402

if __name__ == "__main__":
    print(f"database: {os.environ['DATABASE_URL']}\nadmin token: {os.environ['ADMIN_TOKEN']}  "
          f"factor mode: {os.environ.get('FACTOR_MODE', 'mock')}")
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8000")))
